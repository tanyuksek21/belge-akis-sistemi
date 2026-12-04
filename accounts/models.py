from django.apps import apps
from django.contrib.auth.models import AbstractUser
from django.db import models


def deactivation_blocker(unit):
    """Birim pasife alınamıyorsa nedenini (Türkçe metin), alınabiliyorsa None döndürür."""
    document_model = apps.get_model("documents", "Document")
    active = document_model.objects.filter(status=document_model.Status.ACTIVE)
    held = active.filter(current_unit=unit).count()
    started = active.filter(created_by=unit).count()
    if held or started:
        return (
            f"Bu birimde bekleyen {held} belge var; birimin başlattığı ve dolaşımda olan "
            f"{started} belge var. Pasife almadan önce belgeleri gönderin ya da aktarın, "
            "başlattığı belgeler tamamlanana kadar da bekleyin."
        )
    return None


DELETE_ADVICE = "Bu birimi silemezsiniz; bunun yerine pasife alın."


def deletion_blockers(unit):
    """Birimin silinmesini engelleyen izlerin Türkçe açıklamalarını döndürür (boşsa silinebilir).

    Birimin kendi bildirimleri iz sayılmaz; birimle birlikte silinir.
    """
    document_reasons = [
        ("created_documents", "başlattığı belge"),
        ("held_documents", "elinde tuttuğu belge"),
        ("document_versions", "belge versiyonu (işlemi yapan olarak)"),
        ("sent_movements", "belge hareketi (gönderen olarak)"),
        ("received_movements", "belge hareketi (alan olarak)"),
        ("performed_movements", "belge hareketi (işlemi yapan olarak)"),
    ]
    flow_reasons = [
        ("started_flows", "akışın başlangıç birimi"),
        ("flows", "akışın katılımcısı"),
        ("created_flows", "akışı oluşturan"),
        ("outgoing_transitions", "akış geçişinde gönderen uç"),
        ("incoming_transitions", "akış geçişinde alıcı uç"),
    ]
    blockers = []
    documents = [
        f"{getattr(unit, name).count()} {label}"
        for name, label in document_reasons
        if getattr(unit, name).exists()
    ]
    if documents:
        blockers.append("Belge izi var: " + ", ".join(documents) + ".")
    flows = [
        f"{getattr(unit, name).count()} {label}"
        for name, label in flow_reasons
        if getattr(unit, name).exists()
    ]
    if flows:
        blockers.append("Akışlarda tanımlı: " + ", ".join(flows) + ". Önce akıştan çıkarın.")
    if unit.logentry_set.exists():
        blockers.append("Yönetim panelinde işlem kaydı var; silinirse bu kayıtlar da kaybolur.")
    return blockers


class Unit(AbstractUser):
    class Kind(models.TextChoices):
        ADMIN = "ADMIN", "Yönetici"
        UNIT = "UNIT", "Birim"
        STUDENT = "STUDENT", "Öğrenci"

    display_name = models.CharField("Görünen ad", max_length=150, blank=True)
    kind = models.CharField("Tür", max_length=10, choices=Kind.choices, default=Kind.UNIT)
    password_failures = models.PositiveSmallIntegerField("Art arda yanlış şifre", default=0, editable=False)

    class Meta:
        verbose_name = "Birim"
        verbose_name_plural = "Birimler"

    def __str__(self):
        return self.display_name or self.username

    @property
    def is_admin_unit(self):
        return self.kind == self.Kind.ADMIN or self.is_superuser
