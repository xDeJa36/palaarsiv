
import os
import re
import uuid
import shutil
import threading
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError


BASE = Path(__file__).resolve().parent
WORK = BASE / "downloads"
WORK.mkdir(exist_ok=True)

ALLOWED_HOSTS = (
    "youtube.com", "youtu.be", "instagram.com", "tiktok.com",
    "x.com", "twitter.com", "facebook.com", "fb.watch",
    "dailymotion.com", "dai.ly"
)

app = FastAPI(title="PALA ARŞİV")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

jobs = threading.BoundedSemaphore(2)


class LinkRequest(BaseModel):
    url: str
    audio_only: bool = False


def checked_url(value):
    value = (value or "").strip()
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()

    if parsed.scheme not in ("http", "https") or not host:
        raise HTTPException(400, "Geçerli bir bağlantı girin.")

    if not any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS):
        raise HTTPException(400, "Bu platform desteklenmiyor.")

    return value


def ydl_opts(**extra):
    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 25,
        "retries": 2,
        "merge_output_format": "mp4",
        "extractor_retries": 3,
"force_ipv4": True,
    }
    options.update(extra)
    return options


def clean_name(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name or "video")
    return re.sub(r"\s+", " ", name).strip(" .")[:90] or "video"


@app.get("/version")
def version():
    import yt_dlp
    return {"yt_dlp_version": yt_dlp.version.__version__}
@app.get("/health")
def health():
    return {"status": "ok", "service": "PALA ARŞİV"}


@app.post("/api/info")
def info(req: LinkRequest):
    url = checked_url(req.url)

    try:
        with YoutubeDL(ydl_opts(skip_download=True)) as ydl:
            data = ydl.extract_info(url, download=False)

        if data.get("_type") == "playlist":
            data = next(
                (x for x in data.get("entries", []) if x),
                data
            )

        heights = sorted({
            f["height"]
            for f in data.get("formats", [])
            if f.get("height") and f.get("vcodec") != "none"
        }, reverse=True)

        return {
            "title": data.get("title") or "Video",
            "uploader": data.get("uploader") or data.get("channel") or "",
            "thumbnail": data.get("thumbnail") or "",
            "duration": data.get("duration"),
            "heights": heights[:8],
        }

    except DownloadError as exc:
        raise HTTPException(400, str(exc)[:350])

    except Exception:
        raise HTTPException(
            500,
            "Video bilgisi alınamadı. Bağlantıyı kontrol edip tekrar deneyin."
        )


@app.post("/api/download")
def download(req: LinkRequest):
    url = checked_url(req.url)

    if not jobs.acquire(blocking=False):
        raise HTTPException(
            429,
            "Sunucu şu anda meşgul. Biraz sonra tekrar deneyin."
        )

    job_id = uuid.uuid4().hex
    folder = WORK / job_id
    folder.mkdir()

    try:
        if req.audio_only:
            opts = ydl_opts(
                format="bestaudio/best",
                outtmpl=str(folder / "audio.%(ext)s"),
                postprocessors=[{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }],
            )
        else:
            opts = ydl_opts(
                format="bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
                outtmpl=str(folder / "video.%(ext)s"),
            )

        with YoutubeDL(opts) as ydl:
            data = ydl.extract_info(url, download=True)

        if data.get("_type") == "playlist":
            data = next(
                (x for x in data.get("entries", []) if x),
                data
            )

        if req.audio_only:
            candidates = [
                p for p in folder.glob("audio.mp3")
                if p.is_file()
            ]
        else:
            candidates = [
                p for p in folder.glob("video.*")
                if p.is_file()
            ]

        if not candidates:
            raise RuntimeError("İndirilen dosya bulunamadı.")

        output = max(candidates, key=lambda p: p.stat().st_size)

        filename = clean_name(data.get("title")) + output.suffix

        (folder / "meta.txt").write_text(
            filename + "\n" + output.name,
            encoding="utf-8"
        )

        return {
            "id": job_id,
            "name": filename
        }

    except HTTPException:
        shutil.rmtree(folder, ignore_errors=True)
        raise

    except DownloadError as exc:
        shutil.rmtree(folder, ignore_errors=True)
        raise HTTPException(400, str(exc)[:350])

    except Exception as exc:
        shutil.rmtree(folder, ignore_errors=True)
        raise HTTPException(
            500,
            "İndirme tamamlanamadı: " + str(exc)[:220]
        )

    finally:
        jobs.release()


@app.get("/api/file/{job_id}")
def get_file(job_id: str):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(404, "Dosya bulunamadı.")

    folder = WORK / job_id
    meta = folder / "meta.txt"

    if not meta.exists():
        raise HTTPException(
            404,
            "Dosya bulunamadı veya süresi doldu."
        )

    name, stored = meta.read_text(
        encoding="utf-8"
    ).splitlines()[:2]

    path = folder / stored

    if not path.is_file():
        raise HTTPException(404, "Dosya bulunamadı.")

    return FileResponse(
        path,
        filename=name,
        media_type="application/octet-stream"
    )
