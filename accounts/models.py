from django.contrib.auth.models import AbstractUser
from django.db import models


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
