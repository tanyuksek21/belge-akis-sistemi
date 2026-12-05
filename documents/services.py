import hashlib
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files import File
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.text import Truncator
from django.views.decorators.debug import sensitive_variables

from accounts.models import Unit
from flows.models import UNIT_ORDERING, Flow

from .models import (
    REFERENCE_MAX_LENGTH,
    Document,
    DocumentVersion,
    Movement,
    Notification,
    reference_validator,
)
from .durations import humanize_duration
from .storage import clean_original_name

NOTE_MAX_LENGTH = 500
NOTIFICATION_NOTE_LENGTH = 300


class DocumentError(Exception):
    """Bir iş kuralı ihlal edildiğinde fırlatılır; ileti kullanıcıya gösterilebilir."""


class WrongPassword(DocumentError):
    """İmza için girilen şifre hatalıdır."""


def max_upload_bytes():
    return settings.MAX_UPLOAD_MB * 1024 * 1024


def validate_upload(upload):
    if upload is None:
        raise DocumentError("Bir dosya seçmelisiniz.")
    if not upload.size:
        raise DocumentError("Boş dosya yüklenemez.")
    if upload.size > max_upload_bytes():
        raise DocumentError(f"Dosya en fazla {settings.MAX_UPLOAD_MB} MB olabilir.")


def clean_reference(reference):
    reference = (reference or "").strip()
    if not reference:
        raise DocumentError("Evrak / öğrenci numarası girilmelidir.")
    if len(reference) > REFERENCE_MAX_LENGTH:
        raise DocumentError(f"Numara en fazla {REFERENCE_MAX_LENGTH} karakter olabilir.")
    try:
        reference_validator(reference)
    except ValidationError as error:
        raise DocumentError(error.messages[0]) from error
    return reference


def _clean_note(note, required=False):
    note = (note or "").strip()
    if required and not note:
        raise DocumentError("Not yazmalısınız.")
    if len(note) > NOTE_MAX_LENGTH:
        raise DocumentError(f"Not en fazla {NOTE_MAX_LENGTH} karakter olabilir.")
    return note


def _note_suffix(note):
    return f" Not: {Truncator(note).chars(NOTIFICATION_NOTE_LENGTH)}" if note else ""


def _lock(document):
    pk = getattr(document, "pk", document)
    try:
        return (
            Document.objects.select_for_update(of=("self",))
            .select_related("flow", "created_by", "current_unit")
            .get(pk=pk)
        )
    except Document.DoesNotExist as error:
        raise DocumentError("Belge bulunamadı.") from error


def _lock_active_unit(pk, message):
    """Hedef birimi kilitler ve kilit altında aktif olduğunu doğrular (kilit sırası: önce belge, sonra birim)."""
    try:
        unit = Unit.objects.select_for_update(of=("self",)).get(pk=pk)
    except Unit.DoesNotExist as error:
        raise DocumentError(message) from error
    if not unit.is_active:
        raise DocumentError(message)
    return unit


def _require_holder(document, unit):
    if document.status != Document.Status.ACTIVE:
        raise DocumentError("Tamamlanan belgede değişiklik yapılamaz.")
    if document.current_unit_id != unit.pk:
        raise DocumentError("Belge şu an sizde değil; bu işlemi yapamazsınız.")


def latest_version(document):
    return document.versions.order_by("-number").first()


def _sha256(upload):
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    return digest.hexdigest()


def _create_version(document, unit, action, note, upload=None, source=None):
    top = document.versions.aggregate(top=Max("number"))["top"]
    version = DocumentVersion(
        document=document,
        number=0 if top is None else top + 1,
        created_by_id=unit.pk,
        action=action,
        note=note,
    )
    if upload is not None:
        validate_upload(upload)
        version.original_filename = clean_original_name(upload.name)
        version.size = upload.size
        version.sha256 = _sha256(upload)
        upload.seek(0)
    else:
        version.original_filename = source.original_filename
        version.size = source.size
        version.sha256 = source.sha256
    try:
        if upload is not None:
            version.file.save(version.original_filename, upload, save=False)
        else:
            with source.file.open("rb") as handle:
                version.file.save(version.original_filename, File(handle), save=False)
        version.save()
    except BaseException as error:
        if version.file and version.file.name:
            version.file.storage.delete(version.file.name)
        if isinstance(error, FileNotFoundError):
            raise DocumentError("Önceki versiyonun dosyası depoda bulunamadı.") from error
        raise
    return version


def _touch(document):
    document.save(update_fields=["updated_at"])


def create_document(unit, flow, reference, title, upload):
    reference = clean_reference(reference)
    title = (title or "").strip()
    if len(title) > Document._meta.get_field("title").max_length:
        raise DocumentError("Açıklama çok uzun.")
    with transaction.atomic():
        flow = Flow.objects.select_for_update(of=("self",)).filter(pk=getattr(flow, "pk", flow)).first()
        if flow is None or not flow.is_active:
            raise DocumentError("Bu akış kullanılamıyor.")
        if flow.start_unit_id != unit.pk:
            raise DocumentError("Bu akış için belge başlatma yetkiniz yok.")
        validate_upload(upload)
        document = Document.objects.create(
            flow=flow,
            reference=reference,
            title=title,
            created_by_id=unit.pk,
            current_unit_id=unit.pk,
        )
        _create_version(document, unit, DocumentVersion.Action.UPLOAD, "", upload=upload)
    return document


def add_revision(document, unit, upload, note=""):
    note = _clean_note(note)
    with transaction.atomic():
        document = _lock(document)
        _require_holder(document, unit)
        validate_upload(upload)
        _touch(document)
        return _create_version(document, unit, DocumentVersion.Action.REVISION, note, upload=upload)


@sensitive_variables("password")
def sign_document(document, unit, password, upload=None, note=""):
    note = _clean_note(note)
    if not password or not unit.check_password(password):
        raise WrongPassword("Şifre hatalı; belge imzalanmadı.")
    with transaction.atomic():
        document = _lock(document)
        _require_holder(document, unit)
        if upload is not None:
            validate_upload(upload)
        _touch(document)
        return _create_version(
            document,
            unit,
            DocumentVersion.Action.SIGN,
            note,
            upload=upload,
            source=None if upload is not None else latest_version(document),
        )


def forward_targets(document, unit):
    return document.flow.allowed_targets(unit).filter(is_active=True)


def forward_document(document, unit, target, note=""):
    note = _clean_note(note)
    with transaction.atomic():
        document = _lock(document)
        _require_holder(document, unit)
        target = forward_targets(document, unit).filter(pk=getattr(target, "pk", target)).first()
        if target is None:
            raise DocumentError("Bu belge seçilen birime gönderilemez.")
        target = _lock_active_unit(target.pk, "Bu belge seçilen birime gönderilemez.")
        version = latest_version(document)
        Movement.objects.create(
            document=document,
            from_unit_id=unit.pk,
            to_unit=target,
            version=version,
            kind=Movement.Kind.FORWARD,
            note=note,
            actor_id=unit.pk,
        )
        document.current_unit = target
        document.save(update_fields=["current_unit", "updated_at"])
        Notification.objects.create(
            recipient=target,
            document=document,
            message=(
                f"“{document.reference}” numaralı belge {unit} birimi tarafından size gönderildi."
                f"{_note_suffix(note)}"
            ),
        )
    return document


def return_target(document, unit):
    """Belge son hareketle bu birime gönderilmişse göndereni, değilse None döndürür."""
    last = document.movements.select_related("from_unit").order_by("-id").first()
    if last and last.kind == Movement.Kind.FORWARD and last.to_unit_id == unit.pk:
        return last.from_unit
    return None


def return_document(document, unit, note):
    note = _clean_note(note, required=True)
    with transaction.atomic():
        document = _lock(document)
        _require_holder(document, unit)
        target = return_target(document, unit)
        if target is None:
            raise DocumentError("Bu belge size başka bir birimden gönderilmediği için iade edilemez.")
        target = _lock_active_unit(target.pk, "İade edilecek birim pasif durumda; belge iade edilemedi.")
        Movement.objects.create(
            document=document,
            from_unit_id=unit.pk,
            to_unit=target,
            version=latest_version(document),
            kind=Movement.Kind.RETURN,
            note=note,
            actor_id=unit.pk,
        )
        document.current_unit = target
        document.save(update_fields=["current_unit", "updated_at"])
        Notification.objects.create(
            recipient=target,
            document=document,
            message=(
                f"“{document.reference}” numaralı belge {unit} birimi tarafından iade edildi."
                f"{_note_suffix(note)}"
            ),
        )
    return document


def reassign_targets(document):
    return (
        document.flow.units.filter(is_active=True)
        .exclude(pk=document.current_unit_id)
        .order_by(*UNIT_ORDERING)
    )


def reassign_document(document, admin, to_unit, note):
    note = _clean_note(note, required=True)
    if not admin.is_admin_unit:
        raise DocumentError("Belgeyi yalnızca yönetici başka birime aktarabilir.")
    with transaction.atomic():
        document = _lock(document)
        if document.status != Document.Status.ACTIVE:
            raise DocumentError("Tamamlanan belgede değişiklik yapılamaz.")
        target = reassign_targets(document).filter(pk=getattr(to_unit, "pk", to_unit)).first()
        if target is None:
            raise DocumentError("Belge seçilen birime aktarılamaz.")
        # Birim satırları pk sırasıyla kilitlenir (önce belge, sonra birimler); işlemi yapan yönetici
        # de kilitlenir ki eşzamanlı silme, hareket kaydı yazılırken birimi ortadan kaldıramasın.
        locked_units = {
            unit.pk: unit
            for unit in Unit.objects.select_for_update(of=("self",))
            .filter(pk__in={admin.pk, target.pk})
            .order_by("pk")
        }
        if admin.pk not in locked_units:
            raise DocumentError("Yönetici hesabı bulunamadı; belge aktarılamadı.")
        target = locked_units.get(target.pk)
        if target is None or not target.is_active:
            raise DocumentError("Belge seçilen birime aktarılamaz.")
        previous = document.current_unit
        Movement.objects.create(
            document=document,
            from_unit=previous,
            to_unit=target,
            version=latest_version(document),
            kind=Movement.Kind.REASSIGN,
            note=note,
            actor_id=admin.pk,
        )
        document.current_unit = target
        document.save(update_fields=["current_unit", "updated_at"])
        Notification.objects.create(
            recipient=target,
            document=document,
            message=(
                f"“{document.reference}” numaralı belge yönetici tarafından size aktarıldı "
                f"(önceki birim: {previous}).{_note_suffix(note)}"
            ),
        )
    return document


def can_complete(document, unit):
    return (
        document.status == Document.Status.ACTIVE
        and document.current_unit_id == unit.pk
        and document.created_by_id == unit.pk
        and document.movements.exists()
    )


def complete_document(document, unit):
    with transaction.atomic():
        document = _lock(document)
        _require_holder(document, unit)
        if document.created_by_id != unit.pk:
            raise DocumentError("Belgeyi yalnızca belgeyi başlatan birim tamamlayabilir.")
        if not document.movements.exists():
            raise DocumentError("Belge henüz hiç dolaşmadığı için tamamlanamaz.")
        document.status = Document.Status.COMPLETED
        document.completed_at = timezone.now()
        document.save(update_fields=["status", "completed_at", "updated_at"])
    return document


def can_view_history(document, unit):
    return unit.is_admin_unit or document.created_by_id == unit.pk


def has_touched(document, unit):
    if document.created_by_id == unit.pk:
        return True
    return (
        document.movements.filter(from_unit_id=unit.pk).exists()
        or document.movements.filter(to_unit_id=unit.pk).exists()
    )


TIMELINE_EVENTS = {
    DocumentVersion.Action.UPLOAD: ("Belge açıldı", "＋"),
    DocumentVersion.Action.REVISION: ("Yeni versiyon", "↑"),
    DocumentVersion.Action.SIGN: ("İmzalandı", "✎"),
    Movement.Kind.FORWARD: ("Gönderim", "→"),
    Movement.Kind.RETURN: ("İade", "↩"),
    Movement.Kind.REASSIGN: ("Yönetici aktarımı", "⇄"),
    "COMPLETE": ("Tamamlandı", "✓"),
}


def build_timeline(document, versions, movements, now=None):
    """Versiyon ve hareket kayıtlarını tek, zaman sıralı listede birleştirir.

    Aynı ana düşenlerde sıra kararlıdır: önce versiyon (numara sırası), sonra hareket (kayıt sırası),
    en sonda tamamlama. Belgenin bir birimde başladığı olaylara (açılış ve her hareket) o birimde
    bir sonraki harekete, tamamlamaya ya da şu ana kadar geçen süre eklenir. Sorgu yapmaz.
    """
    now = now or timezone.now()
    events = []

    def add(kind, at, order, seq, **extra):
        label, icon = TIMELINE_EVENTS[kind]
        events.append(
            {
                "kind": kind,
                "css": kind.lower(),
                "label": label,
                "icon": icon,
                "at": at,
                "order": order,
                "seq": seq,
                "actor": None,
                "from_unit": None,
                "to_unit": None,
                "version": "",
                "version_number": None,
                "note": "",
                "stay": "",
                "stay_unit": None,
                "stay_open": False,
                **extra,
            }
        )

    for version in versions:
        add(
            version.action,
            version.created_at,
            0,
            version.number,
            actor=version.created_by,
            version=version.label,
            version_number=version.number,
            note=version.note,
        )
    for movement in movements:
        add(
            movement.kind,
            movement.created_at,
            1,
            movement.pk,
            actor=movement.actor or movement.from_unit,
            from_unit=movement.from_unit,
            to_unit=movement.to_unit,
            version=movement.version.label,
            note=movement.note,
        )
    if document.completed_at:
        add("COMPLETE", document.completed_at, 2, 0, actor=document.created_by)
    events.sort(key=lambda event: (event["at"], event["order"], event["seq"]))

    # Bekleme aralıkları: açılış -> ilk hareket, her hareket -> sonraki hareket / tamamlama / şimdi.
    holds = [event for event in events if event["kind"] == DocumentVersion.Action.UPLOAD]
    holds += [event for event in events if event["order"] == 1]
    holds.sort(key=lambda event: (event["at"], event["order"], event["seq"]))
    closed = document.completed_at
    for index, event in enumerate(holds):
        if index + 1 < len(holds):
            end = holds[index + 1]["at"]
        else:
            end = closed or now
            event["stay_open"] = closed is None
        event["stay"] = humanize_duration(max(end - event["at"], timedelta(0)))
        event["stay_unit"] = event["to_unit"] or document.created_by
    return events
