# Belge Akış Sistemi

Girne Amerikan Üniversitesi (GAU) için okul belgelerinin (ör. diploma başvuru formu) birimler arasında önceden tanımlı akışlar üzerinden dolaştığı bir web uygulaması. Sistem belge içeriğini okumaz; yalnızca dosyayı taşır, versiyonlar ve kimin ne yaptığını kaydeder. Fakülte/bölüm/kişi ayrımı yoktur: hepsi "birim"dir ve her birimin kendi kullanıcı adı ve şifresi vardır. Öğrenciler de kullanıcı olabilir.

Şu an: özel kullanıcı modeli (`accounts.Unit`), giriş/çıkış, yönetici için birim yönetimi ve akış tasarlama (`flows`) ve belge dolaşımı (`documents`: yükleme, versiyonlama, imza, gönderme, iade, bildirim, geçmiş).

## Ekranlar

| Adres | Açıklama | Kimler |
|---|---|---|
| `/` | Gelen Kutusu: birimde bekleyen belgeler ve okunmamış bildirimler | giriş yapmış herkes |
| `/belgeler/yeni/` | Yeni belge (akış, numara, dosya) | akışın başlangıç birimi |
| `/belgeler/<id>/` | Belge sayfası: özet, indirme, işlemler, geçmiş | ilgili birimler (aşağıya bakın) |
| `/belgeler/gonderilenler/` | Başlattığım veya üzerimden geçen belgeler | giriş yapmış herkes |
| `/belgeler/tumu/` | Tüm belgeler (numara araması, akış ve durum filtresi) | yönetici |
| `/sifre/` | Kendi şifresini değiştirme | giriş yapmış herkes |
| `/birimler/` | Birim listesi (tür filtresi, arama, sayfalama); yeni birim, düzenleme, pasife alma, şifre belirleme | yönetici |
| `/akislar/` | Akış listesi; yeni akış, düzenleme, silme | yönetici |
| `/akislar/<id>/duzenle/` | Akış adımı 1: ad, başlangıç birimi, katılımcı birimler | yönetici |
| `/akislar/<id>/gecisler/` | Akış adımı 2: her birimin belgeyi kimlere gönderebileceği, akış özeti ve uyarılar | yönetici |

## Belge dolaşımı

Sistem dosyanın içeriğini okumaz; yalnızca saklar ve taşır. Her dosya türü kabul edilir.

- **Başlatma:** Yalnızca aktif bir akışın başlangıç birimi, o akış için belge açabilir. Evrak/öğrenci numarasını kullanıcı girer (harf, rakam, `-`, `_`, `.`; en çok 64 karakter). Belge versiyon `A` ile başlar ve başlatan birimdedir.
- **Versiyonlar:** `A`, `A1`, `A2`, ... Yeni dosya yüklemek ve imzalamak yeni versiyon oluşturur; eski versiyon asla silinmez ya da değiştirilmez. Her versiyonla birlikte işlemi yapan birim ve not saklanır.
- **İşlemler:** Belgeyi yalnızca o an elinde tutan birim işlem yapar: son versiyonu indirme, yeni versiyon yükleme, imzalama, gönderme, iade, tamamlama. Bir sonraki birim yalnızca son versiyonu görür.
- **İmza:** Birim kendi giriş şifresini girer. Şifre doğruysa, yüklenen imzalı dosya (ya da dosya yüklenmezse son versiyonun kopyası) yeni versiyon olur.
- **Gönderme:** Hedef listesi yalnızca akışta o birim için tanımlı, aktif birimlerden oluşur; alıcıya bildirim gider.
- **İade:** Elindeki birim, belgeyi kendisine en son gönderen birime (akış seçeneklerinden bağımsız) not yazarak geri gönderir; o birime bildirim gider. Belge o birime bir iadeyle döndüyse yeniden iade edilemez; normal gönderme seçenekleriyle devam eder.
- **Tamamlama:** Belge başlangıç birimine döndüğünde (en az bir kez dolaşmışsa) başlangıç birimi belgeyi tamamlar; tamamlanan belgede değişiklik yapılamaz.
- **Kim neyi görür:** Elinde tutan birim belge sayfasını ve yalnızca son versiyonu görür. Daha önce dokunmuş ama elinde tutmayan birim "Gönderilenler" listesinde belgenin kimde olduğunu görür, dosya indiremez. Tüm versiyonlar ve hareketler (eski versiyonları indirme dahil) yöneticiye ve belgeyi başlatan birime açıktır. İlgisiz birim için belge yoktur (404).
- **Dosya saklama:** Dosyalar `MEDIA_ROOT/documents/<belge_id>/<rastgele_ad><uzantı>` altında saklanır; kullanıcının verdiği ad yalnızca veritabanında tutulur. Dosyalar `MEDIA_URL` üzerinden sunulmaz; yalnızca yetki denetimli indirme adresinden, `<numara>_<akış-adı>_<versiyon>.<uzantı>` adıyla ve her zaman `application/octet-stream` olarak iner. `MEDIA_ROOT` yedeklenmelidir.
- **Boyut sınırı:** `MAX_UPLOAD_MB` (varsayılan 25). Boş dosya reddedilir. Ters vekil (nginx vb.) kullanılıyorsa onun gövde sınırı da buna uygun olmalıdır.

Birimler silinmez, pasife alınır. Belgesi olan akış silinemez (pasife alınabilir). Yönetici kendi hesabını pasife alamaz ve türünü değiştiremez.

## Örnek veri

```sh
python manage.py seed_demo [--password ŞİFRE]
```

Örnek birimleri (`yonetici`, `ogrenci_isleri`, `sekreter_bilgisayar`, `danisman_1`, `ogrenci_1` vb.) ve "Diploma Başvuru Formu" ile "Ders Muafiyet Dilekçesi" akışlarını oluşturur. Komut tekrar çalıştırılabilir; var olan birim ve akışlara dokunmaz. Yeni birimlerin şifresi `--password` argümanından, yoksa `DEMO_PASSWORD` ortam değişkeninden alınır; ikisi de yoksa rastgele bir şifre üretilip bir kez ekrana yazılır.

## Yerel çalıştırma

Gereksinim: Python 3.13. Veritabanı olarak varsayılan olarak SQLite (`db.sqlite3`) kullanılır.

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:DEBUG = "1"
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Linux / macOS:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export DEBUG=1
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Uygulama http://127.0.0.1:8000/ adresinde açılır. Yönetim paneli: `/admin/`. Birimler (kullanıcılar) buradan oluşturulur.

Testler: `python manage.py test`

## Docker ile çalıştırma

```sh
cp .env.example .env
# .env içindeki SECRET_KEY ve POSTGRES_PASSWORD değerlerini değiştirin
docker compose up --build -d
docker compose exec web python manage.py createsuperuser
```

Uygulama varsayılan olarak 8000 portunda yayınlanır. Veritabanı ve yüklenen dosyalar adlandırılmış volume'larda (`db_data`, `media_data`) tutulur. Açılışta `migrate` otomatik çalışır.

## Ortam değişkenleri

| Değişken | Açıklama | Varsayılan |
|---|---|---|
| `SECRET_KEY` | Django gizli anahtarı. `DEBUG` kapalıyken zorunlu. | yok |
| `DEBUG` | `1`/`true` ile hata ayıklama modu. | kapalı |
| `ALLOWED_HOSTS` | Virgülle ayrılmış alan adları. | `DEBUG` açıkken `localhost,127.0.0.1`, değilse boş |
| `CSRF_TRUSTED_ORIGINS` | Virgülle ayrılmış kaynaklar (ör. `https://belge.ornek.edu`). | boş |
| `USE_HTTPS` | `1` ise HTTPS yönlendirmesi ve güvenli çerezler açılır (ters vekil `X-Forwarded-Proto` göndermelidir). | kapalı |
| `SECURE_HSTS_SECONDS` | `USE_HTTPS` açıkken HSTS süresi (saniye). | `0` |
| `POSTGRES_HOST` | Tanımlıysa PostgreSQL kullanılır, değilse SQLite. | tanımsız |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | PostgreSQL bağlantı bilgileri. | `belge_akis` / `belge_akis` / boş |
| `POSTGRES_PORT` | PostgreSQL portu. | `5432` |
| `MEDIA_ROOT` | Yüklenen dosyaların klasörü. | `./media` |
| `MAX_UPLOAD_MB` | Yüklenebilecek en büyük dosya boyutu (MB). | `25` |
| `WEB_PORT` | Yalnızca docker compose: ana makinede yayınlanan port. | `8000` |

Logo ve favicon `static/img/` altındadır; dosya adları `config/settings.py` içindeki `BRAND_LOGO` ve `BRAND_FAVICON` ile belirlenir.
