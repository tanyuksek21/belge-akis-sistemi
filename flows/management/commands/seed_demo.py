import os
import secrets

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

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
]


class Command(BaseCommand):
    help = "Örnek birimleri ve akışları oluşturur (tekrar çalıştırılabilir)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            help="Yeni oluşturulan örnek birimlerin şifresi (yoksa DEMO_PASSWORD, o da yoksa rastgele).",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        password = options["password"] or os.environ.get("DEMO_PASSWORD") or ""
        generated = False
        units = {}
        created_units = 0
        for username, display_name, kind in DEMO_UNITS:
            unit = Unit.objects.filter(username=username).first()
            if unit is None:
                if not password:
                    password = secrets.token_urlsafe(12)
                    generated = True
                unit = Unit.objects.create_user(
                    username, password=password, display_name=display_name, kind=kind
                )
                created_units += 1
            units[username] = unit

        created_flows = 0
        for spec in DEMO_FLOWS:
            if Flow.objects.filter(name=spec["name"]).exists():
                continue
            flow = Flow.objects.create(
                name=spec["name"],
                description=spec["description"],
                start_unit=units[spec["start"]],
                created_by=units["yonetici"],
            )
            member_names = {spec["start"]} | {name for pair in spec["transitions"] for name in pair}
            flow.units.set(units[name] for name in member_names)
            FlowTransition.objects.bulk_create(
                FlowTransition(flow=flow, from_unit=units[src], to_unit=units[dst])
                for src, dst in spec["transitions"]
            )
            created_flows += 1

        self.stdout.write(f"Yeni birim: {created_units}, yeni akış: {created_flows}.")
        if generated:
            self.stdout.write(
                f"Rastgele şifre (yalnızca bir kez gösterilir): {password}"
            )
