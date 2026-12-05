import io
import re
from datetime import timedelta

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font

from .durations import humanize_duration

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DATETIME_FORMAT = "dd.mm.yyyy hh:mm"
HEADER_FONT = Font(bold=True)


def export_filename(reference, suffix):
    """Dosya adı güvenli ASCII: yalnızca harf, rakam, nokta, tire ve alt çizgi."""
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", reference or "") or "belge"
    return f"{stem}_{suffix}"


def local_naive(value):
    """openpyxl zaman dilimli değer kabul etmez: proje saat dilimine çevirip tzinfo'yu kaldırır."""
    if value is None:
        return None
    return timezone.localtime(value).replace(tzinfo=None)


def put(sheet, row, column, value):
    """Hücreye yazar. Metin her zaman metin hücresi olur; `=`, `+`, `-`, `@` ile başlasa da formül sayılmaz."""
    cell = sheet.cell(row=row, column=column)
    if value is None:
        return cell
    if isinstance(value, str):
        cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
        cell.data_type = "s"
        if cell.value[:1] in ("=", "+", "-", "@", "\t", "\r", "\n"):
            cell.quotePrefix = True
    else:
        cell.value = value
        if hasattr(value, "year"):
            cell.number_format = DATETIME_FORMAT
    return cell


def _write_table(sheet, headers, rows, widths):
    for column, header in enumerate(headers, start=1):
        cell = put(sheet, 1, column, header)
        cell.font = HEADER_FONT
    for number, row in enumerate(rows, start=2):
        for column, value in enumerate(row, start=1):
            cell = put(sheet, number, column, value)
            cell.alignment = Alignment(vertical="top", wrap_text=isinstance(value, str))
    for column, width in enumerate(widths, start=1):
        sheet.column_dimensions[sheet.cell(row=1, column=column).column_letter].width = width
    sheet.freeze_panes = "A2"


def total_duration_text(document, now):
    end = document.completed_at or now
    text = humanize_duration(max(end - document.created_at, timedelta(0)))
    return text if document.completed_at else f"{text} (devam ediyor)"


def document_summary_rows(document, now):
    return [
        ("Numara", document.reference),
        ("Akış", document.flow.name),
        ("Durum", document.get_status_display()),
        ("Başlatan", str(document.created_by)),
        ("Şu anki birim", str(document.current_unit)),
        ("Açılış zamanı", local_naive(document.created_at)),
        ("Tamamlanma zamanı", local_naive(document.completed_at)),
        ("Toplam süre", total_duration_text(document, now)),
    ]


def timeline_rows(timeline):
    rows = []
    for number, event in enumerate(timeline, start=1):
        stay = event["stay"]
        if stay and event["stay_open"]:
            stay += " (devam ediyor)"
        rows.append(
            (
                number,
                local_naive(event["at"]),
                event["label"],
                str(event["actor"]) if event["actor"] else "",
                str(event["from_unit"]) if event["from_unit"] else "",
                str(event["to_unit"]) if event["to_unit"] else "",
                event["version"],
                event["note"],
                stay,
            )
        )
    return rows


def _to_bytes(workbook):
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def document_history_workbook(document, timeline, now=None):
    now = now or timezone.now()
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Özet"
    _write_table(summary, ("Alan", "Değer"), document_summary_rows(document, now), (24, 44))
    for row in summary.iter_rows(min_row=2, max_col=2):
        row[0].font = HEADER_FONT
        row[1].alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
    history = workbook.create_sheet("Geçmiş")
    _write_table(
        history,
        ("Sıra", "Tarih-saat", "Olay", "Yapan birim", "Kimden", "Kime", "Versiyon", "Not", "Birimde kalma süresi"),
        timeline_rows(timeline),
        (7, 18, 20, 24, 24, 24, 10, 50, 24),
    )
    return _to_bytes(workbook)


def document_list_workbook(documents, now=None):
    now = now or timezone.now()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Belgeler"
    rows = [
        (
            document.reference,
            document.flow.name,
            document.get_status_display(),
            str(document.created_by),
            str(document.current_unit),
            local_naive(document.created_at),
            document.waiting_duration_text,
            "Evet" if document.is_overdue else "Hayır",
        )
        for document in documents
    ]
    _write_table(
        sheet,
        ("Numara", "Akış", "Durum", "Başlatan", "Şu anki birim", "Açılış", "Bekleme süresi", "Gecikmiş mi"),
        rows,
        (18, 28, 14, 24, 24, 18, 20, 12),
    )
    return _to_bytes(workbook)
