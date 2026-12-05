#!/bin/sh
# Belge Akış Sistemi: tek komutla Docker kurulumu.
# Kullanım: ./kur.sh [--ornek-veri-yok]
set -eu

BEKLEME_SANIYE=180
ORNEK_VERI=1

for arg in "$@"; do
  case "$arg" in
    --ornek-veri-yok) ORNEK_VERI=0 ;;
    -h|--yardim)
      echo "Kullanım: ./kur.sh [--ornek-veri-yok]"
      echo "  --ornek-veri-yok   Örnek birimleri ve akışları (seed_demo) yükleme."
      exit 0
      ;;
    *)
      echo "Hata: bilinmeyen seçenek: $arg (kullanım: ./kur.sh [--ornek-veri-yok])" >&2
      exit 2
      ;;
  esac
done

adim() { printf '\n==> %s\n' "$1"; }
bilgi() { printf '    %s\n' "$1"; }
hata() { printf 'Hata: %s\n' "$1" >&2; exit 1; }

cd "$(dirname "$0")"

KURULUM_KOMUTU='sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 docker-buildx git && sudo usermod -aG docker $USER   # ardından oturumu kapatıp açın'

# 1) Docker denetimi
adim "Docker denetleniyor"
if ! command -v docker >/dev/null 2>&1; then
  hata "docker bulunamadı. Ubuntu/Debian için kurulum:
  $KURULUM_KOMUTU
(ayrıntılar: README.md, \"Docker ile çalıştırma\")"
fi
if ! docker compose version >/dev/null 2>&1; then
  hata "\"docker compose\" eklentisi bulunamadı. Ubuntu/Debian için kurulum:
  $KURULUM_KOMUTU
(ayrıntılar: README.md, \"Docker ile çalıştırma\")"
fi
if ! docker info >/dev/null 2>&1; then
  hata "Docker hizmetine bağlanılamadı. Hizmetin çalıştığından ve kullanıcınızın \"docker\" grubunda olduğundan emin olun
  (sudo usermod -aG docker \$USER, ardından oturumu kapatıp açın) ya da komutu yetkili kullanıcıyla çalıştırın."
fi
bilgi "docker ve docker compose hazır."

# 2) .env
rastgele_gizli_anahtar() {
  if command -v python3 >/dev/null 2>&1; then
    python3 -c "import secrets; print(secrets.token_urlsafe(50))"
  else
    # Yalnızca harf, rakam, "-" ve "_" (sed ayırıcısı "|" ile çakışmaz).
    head -c 96 /dev/urandom | base64 | tr -d '\n=' | tr '+/' '-_' | cut -c1-67
  fi
}

rastgele_parola() {
  if command -v python3 >/dev/null 2>&1; then
    python3 -c "import secrets; print(secrets.token_urlsafe(24))"
  else
    head -c 64 /dev/urandom | base64 | tr -d '\n=' | tr '+/' '-_' | cut -c1-32
  fi
}

adim ".env dosyası"
if [ -e .env ]; then
  bilgi ".env zaten var; dokunulmadı (SECRET_KEY ve POSTGRES_PASSWORD değerleri olduğu gibi kullanılıyor)."
  if grep -q '^SECRET_KEY=degistirin-uzun-rastgele-bir-deger' .env 2>/dev/null; then
    bilgi "UYARI: .env içindeki SECRET_KEY hâlâ yer tutucu; web kapsayıcısı başlamaz. Rastgele bir değerle değiştirin."
  fi
else
  [ -f .env.example ] || hata ".env.example bulunamadı; betiği deponun kök klasöründen çalıştırın."
  SECRET_KEY_DEGERI=$(rastgele_gizli_anahtar)
  POSTGRES_PAROLA=$(rastgele_parola)
  [ "${#SECRET_KEY_DEGERI}" -ge 50 ] || hata "Rastgele SECRET_KEY üretilemedi (en az 50 karakter gerekli)."
  [ -n "$POSTGRES_PAROLA" ] || hata "Rastgele POSTGRES_PASSWORD üretilemedi."
  umask 077
  sed -e "s|^SECRET_KEY=.*|SECRET_KEY=$SECRET_KEY_DEGERI|" \
      -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$POSTGRES_PAROLA|" \
      .env.example > .env
  chmod 600 .env
  bilgi ".env oluşturuldu (izin: 600); SECRET_KEY ve POSTGRES_PASSWORD rastgele üretildi."
  bilgi "Başka bir makineden erişecekseniz .env içindeki ALLOWED_HOSTS değerine adresi ekleyin (README: Docker ile çalıştırma, Notlar)."
fi
chmod 600 .env

WEB_PORT=$(sed -n 's/^WEB_PORT=//p' .env | tail -n 1 | tr -cd '0-9')
[ -n "$WEB_PORT" ] || WEB_PORT=8000

# 3) Kapsayıcıları derle ve başlat
adim "Kapsayıcılar derleniyor ve başlatılıyor (ilk seferde birkaç dakika sürebilir)"
docker compose up --build -d

# 4) Web hazır olana kadar bekle
web_hazir() {
  docker compose exec -T web python manage.py migrate --check >/dev/null 2>&1 || return 1
  docker compose exec -T web python -c "
import urllib.request, urllib.error
try:
    urllib.request.urlopen('http://127.0.0.1:8000/', timeout=3)
except urllib.error.HTTPError:
    pass
" >/dev/null 2>&1
}

adim "Web uygulamasının hazır olması bekleniyor (en çok $BEKLEME_SANIYE sn)"
gecen=0
until web_hazir; do
  if [ "$gecen" -ge "$BEKLEME_SANIYE" ]; then
    echo "Hata: web uygulaması $BEKLEME_SANIYE saniye içinde hazır olmadı. Son web günlükleri:" >&2
    docker compose logs web --tail 50 >&2 || true
    exit 1
  fi
  sleep 3
  gecen=$((gecen + 3))
done
bilgi "Web uygulaması hazır."

# 5) Örnek veri
if [ "$ORNEK_VERI" -eq 1 ]; then
  adim "Örnek veri yükleniyor (seed_demo)"
  bilgi "Rastgele üretilen şifreler aşağıda YALNIZCA BİR KEZ yazılır; şimdi not alın."
  bilgi "Betik yeniden çalıştırılırsa var olan hesaplara dokunulmaz ve onların şifreleri yazılmaz."
  echo
  docker compose exec -T web python manage.py seed_demo
else
  adim "Örnek veri atlandı (--ornek-veri-yok)"
  bilgi "Yönetici hesabı için: docker compose exec web python manage.py createsuperuser"
fi

# 6) Sonuç
adim "Kurulum tamamlandı"
bilgi "Adres: http://localhost:$WEB_PORT"
bilgi "Sıradaki adımlar:"
if [ "$ORNEK_VERI" -eq 1 ]; then
  bilgi "  - Yukarıda yazılan şifreyle \"yonetici\" kullanıcısı olarak giriş yapın (şifre yeniden gösterilmez)."
  bilgi "  - Giriş yaptıktan sonra sağ üstteki \"Şifre değiştir\" bağlantısından şifrenizi değiştirin."
else
  bilgi "  - createsuperuser ile oluşturduğunuz hesapla giriş yapın."
fi
bilgi "  - Başka makineden erişim için .env içindeki ALLOWED_HOSTS (ve https için CSRF_TRUSTED_ORIGINS) değerini düzenleyip \"docker compose up -d\" çalıştırın."
bilgi "  - Günlükler: docker compose logs web    Durdurma: docker compose down"
