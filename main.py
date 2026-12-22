
import os
import json
import urllib.request
import urllib.parse
import re
import uuid
import shutil
import threading
import secrets
import time
from pathlib import Path
from urllib.parse import urlparse
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

BASE = Path(__file__).resolve().parent
WORK = BASE / "downloads"
WORK.mkdir(exist_ok=True)

ALLOWED_HOSTS = (
    "instagram.com", "tiktok.com",
    "x.com", "twitter.com", "facebook.com",
    "fb.watch", "dailymotion.com", "dai.ly"
)

app = FastAPI(title="PALA ARŞİV")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

jobs = threading.BoundedSemaphore(2)

# Admin oturumları
admin_sessions = {}
ADMIN_SESSION_SECONDS = 12 * 60 * 60


def save_stat(event_type, platform=None, file_format=None):
    try:
        supabase_url = os.getenv("SUPABASE_URL")
        secret_key = os.getenv("SUPABASE_SECRET_KEY")

        if not supabase_url or not secret_key:
            return

        data = {
            "event_type": event_type,
            "platform": platform,
            "format": file_format
        }

        req = urllib.request.Request(
            supabase_url + "/rest/v1/site_stats",
            data=json.dumps(data).encode("utf-8"),
            headers={
                "apikey": secret_key,
                "Authorization": "Bearer " + secret_key,
                "Content-Type": "application/json",
                "Prefer": "return=minimal"
            },
            method="POST"
        )

        with urllib.request.urlopen(req, timeout=5) as response:
            response.read()

    except Exception as exc:
        print("İstatistik kaydedilemedi:", str(exc))


def get_platform(url):
    host = (urlparse(url).hostname or "").lower()

    platforms = {
        "instagram.com": "Instagram",
        "tiktok.com": "TikTok",
        "x.com": "X",
        "twitter.com": "Twitter",
        "facebook.com": "Facebook",
        "fb.watch": "Facebook",
        "dailymotion.com": "Dailymotion",
        "dai.ly": "Dailymotion"
    }

    for domain, name in platforms.items():
        if host == domain or host.endswith("." + domain):
            return name

    return "Diğer"


class LinkRequest(BaseModel):
    url: str
    audio_only: bool = False


class AdminLoginRequest(BaseModel):
    password: str


def checked_url(value):
    value = (value or "").strip()
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()

    if parsed.scheme not in ("http", "https") or not host:
        raise HTTPException(400, "Geçerli bir bağlantı girin.")

    if not any(
        host == h or host.endswith("." + h)
        for h in ALLOWED_HOSTS
    ):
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
    name = re.sub(
        r'[\\/:*?"<>|\x00-\x1f]',
        "_",
        name or "video"
    )

    return re.sub(r"\s+", " ", name).strip(" .")[:90] or "video"


# -------------------------
# ADMIN GİRİŞ SİSTEMİ
# -------------------------

@app.post("/api/admin/login")
def admin_login(req: AdminLoginRequest):
    admin_password = os.getenv("ADMIN_PASSWORD")

    if not admin_password:
        raise HTTPException(
            503,
            "Admin şifresi sunucuda tanımlanmamış."
        )

    if not secrets.compare_digest(
        req.password,
        admin_password
    ):
        raise HTTPException(401, "Şifre hatalı.")

    now = time.time()

    # Süresi dolan oturumları temizle
    expired = [
        token for token, expiry in admin_sessions.items()
        if expiry < now
    ]

    for token in expired:
        admin_sessions.pop(token, None)

    token = secrets.token_urlsafe(48)

    admin_sessions[token] = (
        now + ADMIN_SESSION_SECONDS
    )

    return {
        "ok": True,
        "token": token,
        "expires_in": ADMIN_SESSION_SECONDS
    }


def check_admin(x_admin_token: str = Header(default=None)):
    if not x_admin_token:
        raise HTTPException(401, "Admin girişi gerekli.")

    expiry = admin_sessions.get(x_admin_token)

    if not expiry or expiry < time.time():
        admin_sessions.pop(x_admin_token, None)

        raise HTTPException(
            401,
            "Oturum süresi dolmuş. Tekrar giriş yapın."
        )

    return True


@app.post("/api/admin/logout")
def admin_logout(
    x_admin_token: str = Header(default=None)
):
    if x_admin_token:
        admin_sessions.pop(x_admin_token, None)

    return {"ok": True}


@app.get("/api/admin/stats")
def admin_stats(
    x_admin_token: str = Header(default=None)
):
    check_admin(x_admin_token)

    supabase_url = os.getenv("SUPABASE_URL")
    secret_key = os.getenv("SUPABASE_SECRET_KEY")

    if not supabase_url or not secret_key:
        raise HTTPException(
            503,
            "İstatistik bağlantısı yapılandırılmamış."
        )

    rows = []
    page_size = 1000
    max_rows = 50000

    try:
        for offset in range(0, max_rows, page_size):
            query = urllib.parse.urlencode({
                "select": "event_type,platform,format,created_at",
                "order": "created_at.desc"
            })

            req = urllib.request.Request(
                supabase_url + "/rest/v1/site_stats?" + query,
                headers={
                    "apikey": secret_key,
                    "Authorization": "Bearer " + secret_key,
                    "Range-Unit": "items",
                    "Range": f"{offset}-{offset + page_size - 1}"
                },
                method="GET"
            )

            with urllib.request.urlopen(req, timeout=20) as response:
                batch = json.loads(response.read().decode("utf-8"))

            rows.extend(batch)

            if len(batch) < page_size:
                break

    except Exception as exc:
        print("İstatistik okuma hatası:", str(exc))

        raise HTTPException(
            502,
            "İstatistikler Supabase üzerinden alınamadı."
        )

    visits = 0
    downloads = 0
    mp3_count = 0
    mp4_count = 0

    platforms = {}
    formats = {}
    daily = {}

    today = datetime.now(timezone.utc).date()

    for i in range(7):
        day = today - timedelta(days=6 - i)

        daily[str(day)] = {
            "visits": 0,
            "downloads": 0
        }

    for row in rows:
        event = row.get("event_type")
        platform = row.get("platform") or "Diğer"
        file_format = (row.get("format") or "").lower()

        if event == "visit":
            visits += 1

        elif event == "download":
            downloads += 1

            platforms[platform] = (
                platforms.get(platform, 0) + 1
            )

            formats[file_format] = (
                formats.get(file_format, 0) + 1
            )

            if file_format == "mp3":
                mp3_count += 1

            if file_format == "mp4":
                mp4_count += 1

        created_at = row.get("created_at")

        if created_at:
            try:
                date_value = datetime.fromisoformat(
                    created_at.replace("Z", "+00:00")
                ).date()

                date_key = str(date_value)

                if date_key in daily:
                    if event == "visit":
                        daily[date_key]["visits"] += 1

                    elif event == "download":
                        daily[date_key]["downloads"] += 1

            except (ValueError, TypeError):
                pass

    return {
        "ok": True,
        "total_visits": visits,
        "total_downloads": downloads,
        "mp3_downloads": mp3_count,
        "mp4_downloads": mp4_count,
        "platforms": platforms,
        "formats": formats,
        "daily": [
            {
                "date": date,
                "visits": values["visits"],
                "downloads": values["downloads"]
            }
            for date, values in daily.items()
        ],
        "records_loaded": len(rows),
        "data_limited": len(rows) >= max_rows
    }


# -------------------------
# NORMAL SİTE ENDPOINTLERİ
# -------------------------

@app.get("/health")
def health():
    import yt_dlp

    return {
        "status": "ok",
        "service": "PALA ARŞİV",
        "yt_dlp_version": yt_dlp.version.__version__
    }


@app.get("/version")
def version():
    import yt_dlp

    return {
        "yt_dlp_version": yt_dlp.version.__version__
    }


@app.post("/api/visit")
def register_visit():
    save_stat("visit")
    return {"ok": True}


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

        output = max(
            candidates,
            key=lambda p: p.stat().st_size
        )

        filename = clean_name(data.get("title")) + output.suffix

        (folder / "meta.txt").write_text(
            filename + "\n" + output.name,
            encoding="utf-8"
        )

        save_stat(
            "download",
            platform=get_platform(url),
            file_format="mp3" if req.audio_only else output.suffix.lstrip(".").lower()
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
