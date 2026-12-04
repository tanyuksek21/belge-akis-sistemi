from django.apps import apps
from django.contrib.auth.models import AbstractUser
from django.db import models


def deactivation_blocker(unit):
    """Birim pasife alınamıyorsa nedenini (Türkçe metin), alınabiliyorsa None döndürür."""
    document_model = apps.get_model("documents", "Document")
    count = document_model.objects.filter(
        current_unit=unit, status=document_model.Status.ACTIVE
    ).count()
    if count:
        return (
            f"Bu birimde bekleyen {count} belge var; "
            "önce belgeleri gönderin ya da aktarın."
        )
    return None


class Unit(AbstractUser):
    class Kind(models.TextChoices):
        ADMIN = "ADMIN", "Yönetici"
        UNIT = "UNIT", "Birim"
        STUDENT = "STUDENT", "Öğrenci"

    display_name = models.CharField("Görünen ad", max_length=150, blank=True)
    kind = models.CharField("Tür", max_length=10, choices=Kind.choices, default=Kind.UNIT)

    class Meta:
        verbose_name = "Birim"
        verbose_name_plural = "Birimler"

    def __str__(self):
        return self.display_name or self.username

    @property
    def is_admin_unit(self):
        return self.kind == self.Kind.ADMIN or self.is_superuser
