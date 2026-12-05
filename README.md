# Belge Akış Sistemi

Girne Amerikan Üniversitesi (GAU) için okul belgelerinin (ör. diploma başvuru formu) birimler arasında önceden tanımlı akışlar üzerinden dolaştığı bir web uygulaması. Sistem belge içeriğini okumaz; yalnızca dosyayı taşır, versiyonlar ve kimin ne yaptığını kaydeder. Fakülte/bölüm/kişi ayrımı yoktur: hepsi "birim"dir ve her birimin kendi kullanıcı adı ve şifresi vardır. Öğrenciler de kullanıcı olabilir.

Şu an: özel kullanıcı modeli (`accounts.Unit`), giriş/çıkış, yönetici için birim yönetimi ve akış tasarlama (`flows`) ve belge dolaşımı (`documents`: yükleme, versiyonlama, imza, gönderme, iade, bildirim, geçmiş).

## Ekranlar

| Adres | Açıklama | Kimler |
|---|---|---|
| `/` | Gelen Kutusu: birimde bekleyen belgeler (bekleme süresi, geciken belgede "Gecikmiş" rozeti) ve okunmamış bildirimler | giriş yapmış herkes |
| `/belgeler/yeni/` | Yeni belge (akış, numara, dosya) | akışın başlangıç birimi |
| `/belgeler/<id>/` | Belge sayfası: özet (bekleme süresi dahil), son hareket, indirme, işlemler, versiyonlar, akış şeması (belgenin bulunduğu birim vurgulu), zaman çizelgesi, yönetici aktarımı, dışa aktarma bağlantıları | ilgili birimler (aşağıya bakın) |
| `/belgeler/<id>/excel/` | Belge geçmişini `.xlsx` indirir ("Özet" ve "Geçmiş" sayfaları; dosya adı `<numara>_gecmis.xlsx`) | yönetici ve belgeyi başlatan birim |
| `/belgeler/<id>/yazdir/` | Yazdırmaya uygun, menüsüz, her zaman açık zeminli geçmiş sayfası; tarayıcının "PDF olarak kaydet" seçeneğiyle PDF alınır | yönetici ve belgeyi başlatan birim |
| `/belgeler/takip/` | Başvurularım: başlattığım belgelerin durumu, şu an kimde, bekleme süresi, gecikme, son hareket ve izlenen birimlerin adım göstergesi (sayfalama, durum filtresi) | en az bir aktif akışın başlangıç birimi ya da belge başlatmış birim |
| `/belgeler/gonderilenler/` | Başlattığım veya üzerimden geçen belgeler | giriş yapmış herkes |
| `/belgeler/tumu/` | Tüm belgeler (numara araması, akış, şu an kimde (`birim`) ve durum filtresi, bekleme süresi sütunu, "yalnızca gecikenler" filtresi) | yönetici |
| `/belgeler/tumu/excel/` | Tüm Belgeler listesini o anki süzgeçlerle `.xlsx` indirir (en çok 5000 satır; aşılırsa indirme yapılmaz, süzgeci daraltmanız istenir) | yönetici |
| `/panel/` | Panel: dolaşımdaki/tamamlanan/geciken sayıları, son 7 ve 30 günde açılan ve tamamlanan belgeler, ortalama tamamlanma süresi, birim başına bekleyen belgeler, akış başına sayılar, en uzun bekleyen 10 belge | yönetici |
| `/sifre/` | Kendi şifresini değiştirme | giriş yapmış herkes |
| `/birimler/` | Birim listesi (tür filtresi, arama, sayfalama); yeni birim, düzenleme, pasife alma, şifre belirleme, izsiz birimi silme (`/birimler/<id>/sil/`) | yönetici |
| `/akislar/` | Akış listesi; yeni akış, düzenleme, silme | yönetici |
| `/akislar/<id>/duzenle/` | Akış adımı 1: ad, başlangıç birimi, katılımcı birimler | yönetici |
| `/akislar/<id>/gecisler/` | Akış adımı 2: her birimin belgeyi kimlere gönderebileceği, akış özeti, akış şeması ve uyarılar | yönetici |

## Akış şeması, panel, takip ve dışa aktarma

- **Akış şeması:** Birimler kutu, geçişler ok olarak sunucuda üretilen satır içi SVG ile çizilir (JavaScript gerekmez; geniş şema doğal boyutunda kalır ve kabı içinde yatay kaydırılır, küçültülüp okunmaz hale getirilmez). Yerleşim `flows/diagram.py` içindeki saf bir fonksiyondur: başlangıç biriminden BFS katmanları soldan sağa, aynı katmandakiler alt alta. Aynı katmandaki birimler arasındaki oklar sağa taşan kavislerdir (katmandan sonraki boşluk buna göre genişler); geri dönüş okları kesikli çizilir, kutuların solundaki sütun aralıklarından inip kutuların altından geçer (kutuların üstünden geçmez); çift yönlü geçişler ayrı yollardan gider. Başlangıç birimi kalın çerçeveli, başlangıçtan ulaşılamayanlar sarı kesikli, başlangıca dönüş yolu olmayanlar kırmızı noktalı, pasif birimler soluk ve etiketlidir (uyarı mantığı geçişler sayfasındakiyle aynıdır); bu yönetimsel işaretler yalnızca yöneticiye gösterilir, belge sayfasında yönetici olmayan birim kutuları işaretsiz görür. Uzun adlar kısaltılır, tam ad kutunun `<title>` öğesindedir. Şema geçişler sayfasında (kayıtlı geçişleri gösterir) ve belge sayfasında (tam geçmişi görenlere, belgenin bulunduğu birim vurgulu) çıkar; metin karşılığı geçişler sayfasındaki özet listesi ve SVG'nin `<desc>` öğesidir. Renkler tema değişkenlerindendir; açık ve koyu temada okunur.
- **Panel:** Sayılar veritabanında toplu sorgularla (`aggregate`/`annotate`) hesaplanır; belge sayısı arttıkça sorgu sayısı büyümez. Ortalama tamamlanma süresi `completed_at - created_at` farkının ortalamasıdır (tamamlanan belge yoksa "—"). Birim satırındaki bağlantı Tüm Belgeler'i o birim ve "Dolaşımda" süzgeciyle açar. Giriş sonrası açılış sayfası yine Gelen Kutusu'dur.
- **Başvurularım:** Yalnızca belgeyi başlatan birimin kendi belgelerini gösterir (başkasının başlattığı belge görünmez; "Gönderilenler" aynen durur). Adım göstergesi belgenin uğradığı birimleri sırayla gösterir, şu anki birim vurguludur; 7'den uzun yollarda ortası "…" ile kısaltılır. Öğrencinin kendi başvurusunu izleyebilmesi için öğrenci biriminin bir akışın başlangıç birimi olması gerekir (aşağıdaki "Öğrenci Belgesi Talebi" örneği); belgeye ayrı bir "ilgili öğrenci" alanı yoktur.
- **Dışa aktarma:** Excel dosyaları `openpyxl` ile üretilir; tarihler `Asia/Famagusta` saatiyle yazılır. Kullanıcı kaynaklı metinler (not, birim adı vb.) `=`, `+`, `-`, `@` ile başlasa bile hücreye metin olarak yazılır, formül olarak çalışmaz. Yazdırma sayfası ve Excel uç noktaları yalnızca GET kabul eder; yetki belge sayfasındakiyle aynıdır (ilgisiz birim için 404, dokunmuş ama tam geçmişe yetkisiz birim için 403).

## Belge dolaşımı

Sistem dosyanın içeriğini okumaz; yalnızca saklar ve taşır. Her dosya türü kabul edilir.

- **Başlatma:** Yalnızca aktif bir akışın başlangıç birimi, o akış için belge açabilir. Evrak/öğrenci numarasını kullanıcı girer (harf, rakam, `-`, `_`, `.`; en çok 64 karakter). Belge versiyon `A` ile başlar ve başlatan birimdedir.
- **Versiyonlar:** `A`, `A1`, `A2`, ... Yeni dosya yüklemek ve imzalamak yeni versiyon oluşturur; eski versiyon asla silinmez ya da değiştirilmez. Her versiyonla birlikte işlemi yapan birim ve not saklanır.
- **İşlemler:** Belgeyi yalnızca o an elinde tutan birim işlem yapar: son versiyonu indirme, yeni versiyon yükleme, imzalama, gönderme, iade, tamamlama. Bir sonraki birim yalnızca son versiyonu görür.
- **İmza:** Birim kendi giriş şifresini girer. Şifre doğruysa, yüklenen imzalı dosya (ya da dosya yüklenmezse son versiyonun kopyası) yeni versiyon olur. Şifre belge kilitlenmeden önce denetlenir. Yanlış şifre denemeleri oturumda değil veritabanında, birim başına sayılır (aynı birimin birden çok oturumu ya da eşzamanlı istekleri sınırı aşamaz). Art arda 5 yanlış şifrede (`SIGN_MAX_FAILURES`) oturum kapatılır ve giriş sayfasına dönülür. Sayaç imza ve `/sifre/` (şifre değiştirmede yanlış eski şifre) için ortaktır; başarılı imza, başarılı şifre değiştirme ve başarılı giriş sayacı sıfırlar.
- **Gönderme:** Hedef listesi yalnızca akışta o birim için tanımlı, aktif birimlerden oluşur; alıcıya bildirim gider (notun ilk 300 karakteri bildirimde yer alır).
- **İade:** Yalnızca belgenin son hareketi size yapılmış bir gönderimse (FORWARD) mümkündür; belge o birimin göndereni olan birime, akış seçeneklerinden bağımsız ve not yazılarak geri gider, o birime bildirim gider. Belge size iade ya da yönetici aktarımıyla geldiyse yeniden iade edilemez; normal gönderme seçenekleriyle devam eder.
- **Tamamlama:** Belgeyi başlatan birim, belge kendisine döndüğünde (en az bir hareketten sonra) belgeyi tamamlar; tamamlanan belgede değişiklik yapılamaz. Denetim akışın o anki başlangıç birimine değil, belgeyi başlatan birime bakar.
- **Yönetici aktarımı:** Yönetici, `Dolaşımda` bir belgeyi belge sayfasındaki "Belgeyi başka birime aktar" bölümünden, akışın katılımcısı olan aktif ve mevcut sahibinden farklı bir birime, akış seçeneklerinden bağımsız olarak aktarır. Not zorunludur. Hareket "Yönetici aktarımı" olarak kaydedilir (önceki sahip, yeni sahip ve işlemi yapan yönetici saklanır) ve yeni sahibe bildirim gider.
- **Takılan belgeler:** Elinde `Dolaşımda` belge bulunan ya da başlattığı belgelerden `Dolaşımda` olan birim pasife alınamaz (birim düzenleme ekranında ve Django yönetim panelinde; hata iletisi iki sayıyı ayrı gösterir); önce belgeler gönderilmeli, aktarılmalı ya da tamamlanmalıdır. Denetim kayıt anında birim satırı kilitlenerek yinelenir; gönderme, iade ve aktarımda da hedef birimin aktifliği kilit altında doğrulanır. Akış geçişleri sayfası, başlangıç birimine geri dönüş yolu olmayan birimler için uyarı verir (kaydetmeyi engellemez).
- **Kim neyi görür:** Elinde tutan birim belge sayfasını, son versiyonu ve "Son hareket" kutusunu görür: kimden geldiği, türü (gönderim, iade, aktarım), tarihi ve notu ile son versiyonun işlemi, yapan birim ve notu. Daha önce dokunmuş ama elinde tutmayan birim "Gönderilenler" listesinde belgenin kimde olduğunu görür; belge sayfasında yalnızca özeti görür (dosya yoktur, indiremez). Eski versiyonlar ve hareketlerin tamamı (eski versiyonları indirme dahil) yalnızca yöneticiye ve belgeyi başlatan birime açıktır. İlgisiz birim için belge yoktur (404).
- **Zaman çizelgesi:** Belge sayfasında, tam geçmişi görebilenlere (yönetici ve belgeyi başlatan birim) versiyon ve hareket kayıtları tek, zaman sıralı dikey çizelgede gösterilir: belge açıldı, yeni versiyon, imza, gönderim, iade, yönetici aktarımı, tamamlama; her olayda tarih, yapan birim, kimden → kime, versiyon, not ve (versiyon olaylarında) eski versiyonu indirme bağlantısı vardır. Belgenin bir birimde başladığı olaylarda o birimde ne kadar kaldığı yazılır ("2 gün 3 saat"; son aralık için "şu an burada"). Aynı ana düşen kayıtlarda sıra sabittir: önce versiyon, sonra hareket, en sonda tamamlama. Elinde tutan ama tam geçmişe yetkisi olmayan birim yalnızca "Son hareket" kutusunu görür.
- **Bekleme süresi ve gecikme:** Dolaşımdaki belgenin bekleme başlangıcı, son hareketinin (gönderim, iade, aktarım) zamanıdır; hareket yoksa oluşturulma zamanıdır (yeni versiyon ve imza süreyi sıfırlamaz). Değer veritabanı sorgusunda hesaplanır, ayrı alan tutulmaz. Süre `OVERDUE_DAYS` günü (varsayılan 3) aşarsa belge "Gecikmiş" sayılır. Gelen Kutusu'nda "X gündür bekliyor" ve rozet, Tüm Belgeler'de bekleme sütunu ve `geciken=1` filtresi (diğer filtre, arama ve sayfalamayla birlikte çalışır) vardır; belge sayfası özetindeki bekleme süresi yalnızca elinde tutan birime ve tam geçmişi görenlere gösterilir. Tamamlanan belgede bekleme süresi ve rozet gösterilmez. Süreler `Asia/Famagusta` saat diliminde, zaman damgalı (aware) değerlerle hesaplanır.
- **Dosya saklama:** Dosyalar `MEDIA_ROOT/documents/<belge_id>/<numara>_<versiyon>_<12 haneli rastgele ek><uzantı>` adıyla saklanır (ör. `documents/12/20201234_A1_3f9c0a7b21de.pdf`); numara doğrulanmış karakterlerden oluşur, kullanıcının verdiği dosya adı yalnızca veritabanında tutulur. Dosyalar `MEDIA_URL` üzerinden sunulmaz; yalnızca yetki denetimli indirme adresinden, `<numara>_<akış-adı>_<versiyon>.<uzantı>` adıyla ve her zaman `application/octet-stream` olarak iner. `MEDIA_ROOT` yedeklenmelidir.
- **Boyut sınırı:** `MAX_UPLOAD_MB` (varsayılan 25). Boş dosya reddedilir. Ayrıca bildirilen istek boyutu `MAX_UPLOAD_MB + 1` MB'ı aşan istekler (girişsiz olanlar dahil) gövde okunmadan 413 ile reddedilir; geçersiz `Content-Length` 400 döner. Ters vekil (nginx vb.) kullanılıyorsa onun gövde sınırı da buna uygun olmalıdır.

Birimler genel olarak silinmez, pasife alınır. Yalnızca yanlışlıkla açılmış, hiç iz bırakmamış birim Birimler ekranından silinebilir (onay sayfası, yalnızca POST); belge izi (başlattığı/elinde tuttuğu belge, versiyon, hareket) ya da akış kaydı (başlangıç birimi, katılımcı, geçiş ucu, akışı oluşturan) ya da yönetim panelinde işlem kaydı olan birim, kendi hesabınız ve son aktif yönetici silinemez; nedenleri onay sayfasında sayılır. Birimin kendi bildirimleri birimle birlikte silinir; kontrol silme anında birim satırı kilitlenerek yinelenir ve silme loglanır. Django yönetim panelinde silme kapalıdır (silme sayfası ve toplu silme eylemi yoktur). Belgesi olan akış silinemez (pasife alınabilir). Kayıttan sonra en az bir aktif yönetici (`Yönetici` türü ya da süper kullanıcı) kalmalıdır; bu denetim hem uygulamadaki birim formunda hem yönetim panelinde uygulanır. Kullanıcı kendi hesabını pasife alamaz ve türünü değiştiremez; yönetim panelinde kendi kaydında `Aktif`, `Süper kullanıcı` ve `Tür` alanları salt okunurdur.

## Tasarım notları

- Karanlık mod: varsayılan olarak tarayıcının sistem tercihi (`prefers-color-scheme`) uygulanır; üst menüdeki "Koyu tema" düğmesiyle (giriş sayfasında da vardır) seçim değiştirilir ve tarayıcıda (`localStorage`) saklanır, sistem tercihini ezer. Tema, `<head>` içinde eşzamanlı yüklenen küçük `static/js/theme.js` ile gövde çizilmeden uygulanır (yanıp sönme olmaz); betik kapalıyken site sistem tercihine göre görünür, düğme gizlenir. Renkler `static/css/app.css` başındaki CSS değişkenlerindedir. Django yönetim paneli (`/admin/`) bu temanın dışındadır.
- Sistem dosya içeriğini okumadığı için, dosya yüklenmeden atılan imza aynı dosyanın yeni versiyon olarak kaydıdır; dosyanın kendisi imzalı hale gelmez. Kimin, ne zaman onayladığı versiyon kaydında (işlemi yapan birim, tarih, not) tutulur.
- İmza şifresi birimin giriş şifresidir; ayrı bir imza anahtarı ya da sertifika yoktur.
- Yerelde SQLite `IMMEDIATE` işlem kipiyle çalışır; eşzamanlı iki işlemde ikincisi "database is locked" hatası yerine kural hatası alır.

## Örnek veri

```sh
python manage.py seed_demo [--password ŞİFRE] [--admin-password ŞİFRE]
```

Örnek birimleri (`yonetici`, `ogrenci_isleri`, `sekreter_bilgisayar`, `danisman_1`, `ogrenci_1` vb.) ve üç akışı oluşturur: "Diploma Başvuru Formu" ve "Ders Muafiyet Dilekçesi" (başlangıç `ogrenci_isleri`) ile "Öğrenci Belgesi Talebi" (başlangıç `ogrenci_1`: `ogrenci_1` → `ogrenci_isleri` → `sekreter_bilgisayar` → geri `ogrenci_isleri` → `ogrenci_1`). Üçüncü akış sayesinde `ogrenci_1` hesabıyla yeni belge açılıp Başvurularım ekranı denenebilir. Komut tekrar çalıştırılabilir; var olan birim ve akışlara (şifre dahil) dokunmaz.

- `yonetici` hesabının şifresi diğer örnek birimlerden ayrıdır. Diğer birimler için `--password` ya da `DEMO_PASSWORD`, yönetici için `--admin-password` ya da `DEMO_ADMIN_PASSWORD` kullanılır.
- Verilmeyen şifre için rastgele bir şifre üretilir ve yalnızca bir kez ekrana yazılır. Yalnızca `--password` verilirse yönetici için rastgele şifre üretilip yazdırılır.
- Verilen şifreler Django şifre doğrulayıcılarından geçmelidir; geçmezse komut hata verip hiçbir şey oluşturmaz.
- Var olan bir örnek kullanıcı beklenenden farklıysa (tür ya da pasif) komut uyarı yazar ve değiştirmez. Sonunda hiç aktif yönetici yoksa da uyarır.

## Yerel çalıştırma

Gereksinim: Python 3.13. Veritabanı olarak varsayılan olarak SQLite (`db.sqlite3`) kullanılır.

Windows (PowerShell). Betik çalıştırma ilkesi `Activate.ps1` dosyasını engellerse etkinleştirmeden devam edin ve komutları doğrudan `.\.venv\Scripts\python.exe` ile çalıştırın (ör. `.\.venv\Scripts\python.exe manage.py runserver`), ya da yalnızca o oturum için `Set-ExecutionPolicy -Scope Process RemoteSigned` çalıştırın.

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

Testler (`DEBUG` açık olmalıdır, aksi halde `SECRET_KEY` istenir):

```powershell
$env:DEBUG = "1"; python manage.py test
```

```sh
DEBUG=1 python manage.py test
```

## Docker ile çalıştırma

### Hızlı kurulum

Docker ve Docker Compose kuruluysa (kurulum komutu aşağıda) tek komut yeter:

```sh
git clone https://github.com/tanyuksek21/belge-akis-sistemi.git
cd belge-akis-sistemi
./kur.sh
```

`kur.sh` sırasıyla: Docker'ı denetler; `.env` yoksa `.env.example`'dan oluşturup rastgele `SECRET_KEY` ve `POSTGRES_PASSWORD` yazar (izin 600; `.env` varsa dokunmaz); `docker compose up --build -d` çalıştırır; web hazır olana kadar bekler (zaman aşımında web günlüğünün son 50 satırını gösterip hata koduyla çıkar); örnek veriyi (`seed_demo`) yükler ve adresi (`http://localhost:<WEB_PORT>`) yazar. Örnek birimlerin rastgele şifreleri yalnızca ilk çalıştırmada ve bir kez ekrana yazılır; betik yeniden çalıştırılabilir, var olan hesapların şifresini yazmaz. Örnek veri istenmiyorsa `./kur.sh --ornek-veri-yok` (sonra `createsuperuser` ile yönetici oluşturun). Başka makineden erişim için `.env` içindeki `ALLOWED_HOSTS` değerini düzenleyin (aşağıdaki Notlar).

### Elle kurulum

Bu yol Ubuntu 26.04 LTS üzerinde Docker 29.1 ve Docker Compose 2.40 ile denenmiştir. Docker kurulu değilse (Ubuntu/Debian):

```sh
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2 docker-buildx git
sudo usermod -aG docker $USER   # ardından oturumu kapatıp açın
```

Depoyu alın:

```sh
git clone https://github.com/tanyuksek21/belge-akis-sistemi.git
cd belge-akis-sistemi
```

Kurulum:

```sh
cp .env.example .env
# .env içindeki SECRET_KEY, POSTGRES_PASSWORD ve ALLOWED_HOSTS değerlerini düzenleyin
docker compose up --build -d
docker compose exec web python manage.py createsuperuser
```

`SECRET_KEY` rastgele ve en az 50 karakter olmalıdır; `.env.example` içindeki yer tutucu değer ya da kısa anahtarlar `DEBUG` kapalıyken reddedilir. Anahtar üretmek için:

```sh
python3 -c "import secrets; print(secrets.token_urlsafe(50))"
```

`createsuperuser` yerine örnek birimleri ve akışları yüklemek için (şifreler verilmezse rastgele üretilip bir kez ekrana yazılır):

```sh
docker compose exec web python manage.py seed_demo
```

Testleri kapsayıcı içinde PostgreSQL üzerinde çalıştırmak için:

```sh
docker compose exec web python manage.py test
```

Durdurmak için `docker compose down` (veriler volume'larda kalır; `-v` eklenirse veritabanı ve yüklenen dosyalar silinir).

Notlar:

- Kapsayıcılar başladıktan sonra uygulamanın hazır olması birkaç saniye sürebilir; hemen bağlanamıyorsanız kısa süre bekleyip yeniden deneyin.
- Site açılmıyorsa `docker compose ps` ve `docker compose logs web` ile bakın. `.env` içindeki `SECRET_KEY` yer tutucu bırakılırsa web kapsayıcısı sürekli yeniden başlar ve nedeni logda yazar.
- `ALLOWED_HOSTS` değerine sunucunun IP adresini ve/veya alan adını ekleyin (ör. `ALLOWED_HOSTS=localhost,127.0.0.1,10.0.0.5,belge.ornek.edu`); listede olmayan adresten gelen her istek 400 döner. Alan adıyla `https` kullanıyorsanız `CSRF_TRUSTED_ORIGINS` değerini de ekleyin.
- `POSTGRES_PASSWORD` yalnızca veritabanı ilk oluşturulurken uygulanır. Sonradan `.env` içinde değiştirmek var olan veritabanının şifresini değiştirmez; bağlantı hatası alırsınız. Şifreyi veritabanında da değiştirin ya da (veri kaybını göze alarak) `db_data` volume'unu silin.
- Hata ayıklama: `docker compose logs web` (uygulama hataları, reddedilen Host istekleri ve erişim kaydı burada görünür); veritabanı için `docker compose logs db`.

Uygulama varsayılan olarak 8000 portunda yayınlanır. Veritabanı ve yüklenen dosyalar adlandırılmış volume'larda (`db_data`, `media_data`) tutulur. Açılışta `migrate` otomatik çalışır.

## Ortam değişkenleri

| Değişken | Açıklama | Varsayılan |
|---|---|---|
| `SECRET_KEY` | Django gizli anahtarı. `DEBUG` kapalıyken zorunlu; en az 50 karakter, yer tutucu olmayan bir değer. | yok |
| `DEBUG` | `1`/`true` ile hata ayıklama modu. | kapalı |
| `ALLOWED_HOSTS` | Virgülle ayrılmış alan adları. | `DEBUG` açıkken `localhost,127.0.0.1`, değilse boş |
| `CSRF_TRUSTED_ORIGINS` | Virgülle ayrılmış kaynaklar (ör. `https://belge.ornek.edu`). | boş |
| `USE_HTTPS` | `1` ise HTTPS yönlendirmesi ve güvenli çerezler açılır (ters vekil `X-Forwarded-Proto` göndermelidir). | kapalı |
| `SECURE_HSTS_SECONDS` | `USE_HTTPS` açıkken HSTS süresi (saniye). | `0` |
| `POSTGRES_HOST` | Tanımlıysa PostgreSQL kullanılır, değilse SQLite. | tanımsız |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | PostgreSQL bağlantı bilgileri. | `belge_akis` / `belge_akis` / boş |
| `POSTGRES_PORT` | PostgreSQL portu. | `5432` |
| `MEDIA_ROOT` | Yüklenen dosyaların klasörü. | `./media` |
| `SIGN_MAX_FAILURES` | Oturum kapatılmadan önce izin verilen art arda yanlış şifre sayısı (imza ve şifre değiştirme için birim başına ortak sayılır; başarılı girişte sıfırlanır). | `5` |
| `MAX_UPLOAD_MB` | Yüklenebilecek en büyük dosya boyutu (MB). Boş bırakılırsa varsayılan; tam sayı değilse başlangıçta hata verir. | `25` |
| `OVERDUE_DAYS` | Dolaşımdaki belgenin kaç günden uzun beklediğinde "Gecikmiş" sayılacağı. Pozitif tam sayı olmalı; değilse başlangıçta hata verir. | `3` |
| `DEMO_PASSWORD` / `DEMO_ADMIN_PASSWORD` | Yalnızca `seed_demo`: örnek birimlerin / `yonetici` hesabının şifresi. | rastgele |
| `WEB_PORT` | Yalnızca docker compose: ana makinede yayınlanan port. | `8000` |

Logo ve favicon `static/img/` altındadır; dosya adları `config/settings.py` içindeki `BRAND_LOGO` ve `BRAND_FAVICON` ile belirlenir.
