from datetime import timedelta

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import DateTimeField, F, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from .durations import humanize_duration

from .storage import STORED_PATH_MAX_LENGTH, stored_path

REFERENCE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z"
REFERENCE_MAX_LENGTH = 64

reference_validator = RegexValidator(
    REFERENCE_PATTERN,
    "Numara yalnızca harf, rakam, “-”, “_” ve “.” içerebilir ve harf ya da rakamla başlamalıdır.",
)


def version_label(number):
    if number is None:
        return ""
    return "A" if number == 0 else f"A{number}"


def version_upload_path(instance, filename):
    return stored_path(
        instance.document_id, instance.document.reference, instance.label, instance.original_filename
    )


class AppendOnlyModel(models.Model):
    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Bu kayıt değiştirilemez.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Bu kayıt silinemez.")


class DocumentQuerySet(models.QuerySet):
    def with_latest_number(self):
        latest = DocumentVersion.objects.filter(document=OuterRef("pk")).order_by("-number")
        return self.annotate(latest_number=Subquery(latest.values("number")[:1]))

    def with_waiting_since(self):
        """Belgenin şu anki birimde bekleme başlangıcı: son hareketin zamanı, hareket yoksa oluşturulma zamanı."""
        last_move = Movement.objects.filter(document=OuterRef("pk")).order_by("-id")
        return self.annotate(
            waiting_since=Coalesce(
                Subquery(last_move.values("created_at")[:1]),
                F("created_at"),
                output_field=DateTimeField(),
            )
        )

    def overdue(self):
        """Dolaşımdaki ve bekleme süresi OVERDUE_DAYS eşiğini aşmış belgeler (with_waiting_since gerekir)."""
        limit = timezone.now() - timedelta(days=settings.OVERDUE_DAYS)
        return self.filter(status=Document.Status.ACTIVE, waiting_since__lt=limit)


class Document(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Dolaşımda"
        COMPLETED = "COMPLETED", "Tamamlandı"

    flow = models.ForeignKey(
        "flows.Flow", verbose_name="Akış", on_delete=models.PROTECT, related_name="documents"
    )
    reference = models.CharField(
        "Evrak / öğrenci numarası",
        max_length=REFERENCE_MAX_LENGTH,
        validators=[reference_validator],
    )
    title = models.CharField("Açıklama", max_length=200, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Başlatan birim",
        on_delete=models.PROTECT,
        related_name="created_documents",
    )
    current_unit = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Şu an bulunduğu birim",
        on_delete=models.PROTECT,
        related_name="held_documents",
    )
    status = models.CharField("Durum", max_length=10, choices=Status.choices, default=Status.ACTIVE)
    created_at = models.DateTimeField("Oluşturulma", auto_now_add=True)
    updated_at = models.DateTimeField("Güncellenme", auto_now=True)
    completed_at = models.DateTimeField("Tamamlanma", null=True, blank=True)

    objects = DocumentQuerySet.as_manager()

    class Meta:
        ordering = ["-updated_at", "-id"]
        verbose_name = "Belge"
        verbose_name_plural = "Belgeler"
        indexes = [models.Index(fields=["current_unit", "status"], name="documents_holder_idx")]

    def __str__(self):
        return self.reference

    @property
    def latest_label(self):
        return version_label(getattr(self, "latest_number", None))

    @property
    def is_active(self):
        return self.status == self.Status.ACTIVE

    @property
    def waiting_delta(self):
        """Şu anki birimde geçen süre; yalnızca dolaşımdaki ve with_waiting_since ile yüklenmiş belgede."""
        since = getattr(self, "waiting_since", None)
        if since is None or not self.is_active:
            return None
        return max(timezone.now() - since, timedelta(0))

    @property
    def is_overdue(self):
        delta = self.waiting_delta
        return delta is not None and delta > timedelta(days=settings.OVERDUE_DAYS)

    @property
    def waiting_duration_text(self):
        delta = self.waiting_delta
        return "" if delta is None else humanize_duration(delta)

    @property
    def waiting_text(self):
        delta = self.waiting_delta
        if delta is None:
            return ""
        if delta.days >= 1:
            return f"{delta.days} gündür bekliyor"
        return "1 günden kısa süredir bekliyor"


class DocumentVersion(AppendOnlyModel):
    class Action(models.TextChoices):
        UPLOAD = "UPLOAD", "İlk yükleme"
        REVISION = "REVISION", "Yeni dosya yüklendi"
        SIGN = "SIGN", "İmzalandı"

    document = models.ForeignKey(
        Document, verbose_name="Belge", on_delete=models.PROTECT, related_name="versions"
    )
    number = models.PositiveIntegerField("Sıra")
    file = models.FileField("Dosya", upload_to=version_upload_path, max_length=STORED_PATH_MAX_LENGTH)
    original_filename = models.CharField("Özgün dosya adı", max_length=255)
    size = models.PositiveBigIntegerField("Boyut (bayt)")
    sha256 = models.CharField("SHA-256", max_length=64)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="İşlemi yapan birim",
        on_delete=models.PROTECT,
        related_name="document_versions",
    )
    action = models.CharField("İşlem", max_length=10, choices=Action.choices)
    note = models.CharField("Not", max_length=500, blank=True)
    created_at = models.DateTimeField("Tarih", auto_now_add=True)

    class Meta:
        ordering = ["document_id", "number"]
        verbose_name = "Belge versiyonu"
        verbose_name_plural = "Belge versiyonları"
        constraints = [
            models.UniqueConstraint(fields=["document", "number"], name="documents_unique_version")
        ]

    def __str__(self):
        return f"{self.document} / {self.label}"

    @property
    def label(self):
        return version_label(self.number)


class Movement(AppendOnlyModel):
    class Kind(models.TextChoices):
        FORWARD = "FORWARD", "Gönderim"
        RETURN = "RETURN", "İade"
        REASSIGN = "REASSIGN", "Yönetici aktarımı"

    document = models.ForeignKey(
        Document, verbose_name="Belge", on_delete=models.PROTECT, related_name="movements"
    )
    from_unit = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Gönderen birim",
        on_delete=models.PROTECT,
        related_name="sent_movements",
    )
    to_unit = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Alıcı birim",
        on_delete=models.PROTECT,
        related_name="received_movements",
    )
    version = models.ForeignKey(
        DocumentVersion,
        verbose_name="Versiyon",
        on_delete=models.PROTECT,
        related_name="movements",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="İşlemi yapan birim",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="performed_movements",
    )
    kind = models.CharField("Tür", max_length=10, choices=Kind.choices)
    note = models.CharField("Not", max_length=500, blank=True)
    created_at = models.DateTimeField("Tarih", auto_now_add=True)

    class Meta:
        ordering = ["id"]
        verbose_name = "Hareket"
        verbose_name_plural = "Hareketler"
        indexes = [
            models.Index(fields=["document", "to_unit"], name="documents_move_to_idx"),
            models.Index(fields=["from_unit"], name="documents_move_from_idx"),
        ]

    def __str__(self):
        return f"{self.from_unit} → {self.to_unit}"


class Notification(models.Model):
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Alıcı",
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    document = models.ForeignKey(
        Document, verbose_name="Belge", on_delete=models.CASCADE, related_name="notifications"
    )
    message = models.TextField("Mesaj")
    is_read = models.BooleanField("Okundu", default=False)
    created_at = models.DateTimeField("Tarih", auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "Bildirim"
        verbose_name_plural = "Bildirimler"
        indexes = [models.Index(fields=["recipient", "is_read"], name="documents_notif_idx")]

    def __str__(self):
        return self.message
