# Belge Akış Sistemi

Girne Amerikan Üniversitesi (GAU) için okul belgelerinin (ör. diploma başvuru formu) birimler arasında önceden tanımlı akışlar üzerinden dolaştığı bir web uygulaması. Sistem belge içeriğini okumaz; yalnızca dosyayı taşır, versiyonlar ve kimin ne yaptığını kaydeder. Fakülte/bölüm/kişi ayrımı yoktur: hepsi "birim"dir ve her birimin kendi kullanıcı adı ve şifresi vardır. Öğrenciler de kullanıcı olabilir.

Şu an: proje iskeleti, özel kullanıcı modeli (`accounts.Unit`), giriş/çıkış, boş "Gelen Kutusu" sayfası, yönetici için birim yönetimi ve akış tasarlama (`flows`). Belge (`documents`) uygulaması sonraki aşamada eklenecek.

## Ekranlar

| Adres | Açıklama | Kimler |
|---|---|---|
| `/` | Gelen Kutusu | giriş yapmış herkes |
| `/sifre/` | Kendi şifresini değiştirme | giriş yapmış herkes |
| `/birimler/` | Birim listesi (tür filtresi, arama, sayfalama); yeni birim, düzenleme, pasife alma, şifre belirleme | yönetici |
| `/akislar/` | Akış listesi; yeni akış, düzenleme, silme | yönetici |
| `/akislar/<id>/duzenle/` | Akış adımı 1: ad, başlangıç birimi, katılımcı birimler | yönetici |
| `/akislar/<id>/gecisler/` | Akış adımı 2: her birimin belgeyi kimlere gönderebileceği, akış özeti ve uyarılar | yönetici |

Birimler silinmez, pasife alınır. Yönetici kendi hesabını pasife alamaz ve türünü değiştiremez.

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
| `WEB_PORT` | Yalnızca docker compose: ana makinede yayınlanan port. | `8000` |

Logo ve favicon `static/img/` altındadır; dosya adları `config/settings.py` içindeki `BRAND_LOGO` ve `BRAND_FAVICON` ile belirlenir.
