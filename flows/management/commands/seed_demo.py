import os
import secrets

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from flows.models import Flow, FlowTransition

Unit = get_user_model()
Kind = Unit.Kind

DEMO_UNITS = [
    ("yonetici", "Yönetici", Kind.ADMIN),
    ("ogrenci_isleri", "Öğrenci İşleri", Kind.UNIT),
    ("sekreter_bilgisayar", "Sekreter (Bilgisayar)", Kind.UNIT),
    ("sekreter_elektrik", "Sekreter (Elektrik)", Kind.UNIT),
    ("danisman_1", "Danışman 1", Kind.UNIT),
    ("danisman_2", "Danışman 2", Kind.UNIT),
    ("bolum_baskani_bilgisayar", "Bölüm Başkanı (Bilgisayar)", Kind.UNIT),
    ("dekanlik", "Dekanlık", Kind.UNIT),
    ("ogrenci_1", "Öğrenci 1", Kind.STUDENT),
    ("ogrenci_2", "Öğrenci 2", Kind.STUDENT),
]

DEMO_FLOWS = [
    {
        "name": "Diploma Başvuru Formu",
        "description": "Diploma başvuru formunun onay akışı.",
        "start": "ogrenci_isleri",
        "transitions": [
            ("ogrenci_isleri", "sekreter_bilgisayar"),
            ("sekreter_bilgisayar", "danisman_1"),
            ("sekreter_bilgisayar", "danisman_2"),
            ("sekreter_bilgisayar", "ogrenci_isleri"),
            ("danisman_1", "bolum_baskani_bilgisayar"),
            ("danisman_2", "bolum_baskani_bilgisayar"),
            ("bolum_baskani_bilgisayar", "sekreter_bilgisayar"),
        ],
    },
    {
        "name": "Ders Muafiyet Dilekçesi",
        "description": "Ders muafiyet dilekçesinin onay akışı.",
        "start": "ogrenci_isleri",
        "transitions": [
            ("ogrenci_isleri", "sekreter_bilgisayar"),
            ("sekreter_bilgisayar", "bolum_baskani_bilgisayar"),
            ("bolum_baskani_bilgisayar", "dekanlik"),
            ("dekanlik", "ogrenci_isleri"),
        ],
    },
    {
        "name": "Öğrenci Belgesi Talebi",
        "description": "Öğrencinin başlattığı belge talebi; Başvurularım ekranından izlenir.",
        "start": "ogrenci_1",
        "transitions": [
            ("ogrenci_1", "ogrenci_isleri"),
            ("ogrenci_isleri", "sekreter_bilgisayar"),
            ("sekreter_bilgisayar", "ogrenci_isleri"),
            ("ogrenci_isleri", "ogrenci_1"),
        ],
    },
]


ADMIN_USERNAME = "yonetici"


def generate_password():
    for _ in range(10):
        candidate = secrets.token_urlsafe(16)
        try:
            validate_password(candidate)
        except ValidationError:
            continue
        return candidate
    raise CommandError("Geçerli bir rastgele şifre üretilemedi; --password ile şifre verin.")


def check_password_strength(label, password):
    try:
        validate_password(password)
    except ValidationError as error:
        raise CommandError(f"{label} şifre geçersiz: " + " ".join(error.messages))


class Command(BaseCommand):
    help = "Örnek birimleri ve akışları oluşturur (tekrar çalıştırılabilir)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            help=(
                "Yeni oluşturulan örnek birimlerin şifresi "
                "(yoksa DEMO_PASSWORD, o da yoksa rastgele). Yönetici hesabı hariç."
            ),
        )
        parser.add_argument(
            "--admin-password",
            help=(
                "Yeni oluşturulan yonetici hesabının şifresi "
                "(yoksa DEMO_ADMIN_PASSWORD, o da yoksa rastgele)."
            ),
        )

    @transaction.atomic
    def handle(self, *args, **options):
        passwords = {
            "unit": options["password"] or os.environ.get("DEMO_PASSWORD") or "",
            "admin": options["admin_password"] or os.environ.get("DEMO_ADMIN_PASSWORD") or "",
        }
        check_labels = {"unit": "Birim", "admin": "Yönetici"}
        for role, value in passwords.items():
            if value:
                check_password_strength(check_labels[role], value)

        generated = {}
        units = {}
        created_units = 0
        for username, display_name, kind in DEMO_UNITS:
            unit = Unit.objects.filter(username=username).first()
            if unit is None:
                role = "admin" if username == ADMIN_USERNAME else "unit"
                if not passwords[role]:
                    passwords[role] = generate_password()
                    generated[role] = passwords[role]
                unit = Unit.objects.create_user(
                    username, password=passwords[role], display_name=display_name, kind=kind
                )
                created_units += 1
            else:
                self.warn_if_unexpected(unit, kind)
            units[username] = unit

        created_flows = 0
        for spec in DEMO_FLOWS:
            if Flow.objects.filter(name=spec["name"]).exists():
                continue
            flow = Flow.objects.create(
                name=spec["name"],
                description=spec["description"],
                start_unit=units[spec["start"]],
                created_by=units[ADMIN_USERNAME],
            )
            member_names = {spec["start"]} | {name for pair in spec["transitions"] for name in pair}
            flow.units.set(units[name] for name in member_names)
            FlowTransition.objects.bulk_create(
                FlowTransition(flow=flow, from_unit=units[src], to_unit=units[dst])
                for src, dst in spec["transitions"]
            )
            created_flows += 1

        self.stdout.write(f"Yeni birim: {created_units}, yeni akış: {created_flows}.")
        if "admin" in generated:
            self.stdout.write(
                f"Rastgele şifre, {ADMIN_USERNAME} (yalnızca bir kez gösterilir): {generated['admin']}"
            )
        if "unit" in generated:
            self.stdout.write(
                f"Rastgele şifre, diğer örnek birimler (yalnızca bir kez gösterilir): {generated['unit']}"
            )
        if not Unit.objects.filter(Q(kind=Kind.ADMIN) | Q(is_superuser=True), is_active=True).exists():
            self.warn("Sistemde aktif yönetici yok; birim ve akış yönetimi için createsuperuser ile yönetici oluşturun.")

    def warn(self, message):
        self.stdout.write(self.style.WARNING(f"Uyarı: {message}"))

    def warn_if_unexpected(self, unit, expected_kind):
        if unit.kind != expected_kind:
            self.warn(
                f"{unit.username} zaten var ama türü {unit.get_kind_display()}; "
                f"örnek veri {Kind(expected_kind).label} bekliyor. Dokunulmadı."
            )
        if not unit.is_active:
            self.warn(f"{unit.username} zaten var ve pasif. Dokunulmadı.")
