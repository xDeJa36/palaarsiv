# PALA ARŞİV

## Render (backend)
1. GitHub deposuna bu klasördeki tüm dosyaları yükleyin.
2. Render'da **New + → Blueprint** seçin ve GitHub deposunu bağlayın.
3. `render.yaml` üzerinden servisi oluşturun.
4. Deploy tamamlanınca `https://...onrender.com/health` adresinde `{"status":"ok"}` görmelisiniz.

## Vercel (frontend)
1. Vercel'de **Add New → Project** seçin.
2. Aynı GitHub deposunu içe aktarın.
3. Root Directory alanını boş bırakıp Deploy edin.
4. Yayındaki siteyi ilk açışta Render API adresini soracaktır. Render servis adresini `https://...onrender.com` biçiminde girin.

## Notlar
- İlk kurulum ve test amaçlıdır. Render ücretsiz servisleri boşta kaldığında uykuya geçebilir; ilk istek yavaş olabilir.
- Ücretsiz servislerin disk alanı kalıcı değildir. Geçici dosyalar için kullanılır; büyük/uzun videolarda limitlere takılabilir.
- Platformların erişim, hesap, telif ve kullanım şartları geçerlidir. DRM veya erişim kısıtlamalarını aşmaya yönelik değildir.
- CORS ilk kurulum kolaylığı için açıktır; üretimde Vercel alan adına sınırlandırılmalıdır.
