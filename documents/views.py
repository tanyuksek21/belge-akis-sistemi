import logging
from collections import defaultdict

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404, HttpResponse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_POST

from accounts.permissions import admin_required
from accounts.security import register_password_failure, reset_password_failures
from flows.diagram import build_flow_diagram
from flows.models import Flow

from accounts.models import Unit

from . import exports, services
from .forms import (
    DocumentCreateForm,
    ForwardForm,
    ReassignForm,
    ReturnForm,
    RevisionForm,
    SignForm,
)
from .models import Document, DocumentVersion, Movement, Notification
from .storage import download_name

logger = logging.getLogger(__name__)

DOCUMENTS_PER_PAGE = 25
EXPORT_MAX_ROWS = 5000
TRACK_STEPS_SHOWN = 7
MAX_ID_DIGITS = 18


def _flash_form_errors(request, form):
    for errors in form.errors.values():
        for error in errors:
            messages.error(request, error)


def _paged_params(request):
    params = request.GET.copy()
    params.pop("page", None)
    return params.urlencode()


@login_required
def document_create(request):
    if not Flow.objects.filter(start_unit=request.user, is_active=True).exists():
        raise PermissionDenied
    form = DocumentCreateForm(request.POST or None, request.FILES or None, unit=request.user)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            document = services.create_document(
                request.user, data["flow"], data["reference"], data["title"], data["file"]
            )
        except services.DocumentError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, f"“{document.reference}” numaralı belge oluşturuldu (versiyon A).")
            return redirect("document_detail", pk=document.pk)
    return render(request, "documents/document_form.html", {"form": form})


def _visible_document(request, pk):
    document = get_object_or_404(
        Document.objects.select_related("flow", "created_by", "current_unit")
        .with_latest_number()
        .with_waiting_since(),
        pk=pk,
    )
    unit = request.user
    holds = document.current_unit_id == unit.pk
    history = services.can_view_history(document, unit)
    if not (holds or history or services.has_touched(document, unit)):
        raise Http404
    return document, holds, history


@login_required
def document_detail(request, pk):
    document, holds, history = _visible_document(request, pk)
    unit = request.user
    context = {"document": document, "can_history": history, "holds": holds}
    versions = None
    if history:
        versions = list(document.versions.select_related("created_by").order_by("-number"))
        context["versions"] = versions
        movements = list(
            document.movements.select_related("from_unit", "to_unit", "version", "actor").order_by("id")
        )
        context["timeline"] = services.build_timeline(document, versions, movements)
        context["diagram"] = build_flow_diagram(
            document.flow,
            current_unit_id=document.current_unit_id,
            compact=True,
            prefix="fdd",
            show_admin=request.user.is_admin_unit,
        )
    latest = versions[0] if versions else document.versions.select_related("created_by").order_by("-number").first()
    context["latest"] = latest
    if holds:
        context["last_movement"] = (
            document.movements.select_related("from_unit").order_by("-id").first()
        )
    context["is_admin"] = unit.is_admin_unit
    context["show_waiting"] = (holds or history) and document.is_active
    can_act = holds and document.is_active
    context["can_act"] = can_act
    if can_act:
        context["revision_form"] = RevisionForm()
        context["sign_form"] = SignForm()
        context["forward_form"] = ForwardForm(document=document, unit=unit)
        context["return_form"] = ReturnForm()
        context["return_target"] = services.return_target(document, unit)
        context["can_complete"] = services.can_complete(document, unit)
    if unit.is_admin_unit and document.is_active:
        context["reassign_form"] = ReassignForm(document=document)
    return render(request, "documents/document_detail.html", context)


def _file_response(version, document):
    try:
        handle = version.file.open("rb")
    except FileNotFoundError:
        logger.error("Belge dosyası depoda yok: belge=%s versiyon=%s", document.pk, version.number)
        raise Http404 from None
    response = FileResponse(
        handle,
        as_attachment=True,
        filename=download_name(
            document.reference, document.flow.name, version.label, version.original_filename
        ),
        content_type="application/octet-stream",
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
def document_download(request, pk):
    document, holds, history = _visible_document(request, pk)
    if not (holds and document.is_active):
        raise PermissionDenied
    return _file_response(services.latest_version(document), document)


@login_required
def document_version_download(request, pk, number):
    document, holds, history = _visible_document(request, pk)
    if not history:
        raise PermissionDenied
    version = get_object_or_404(DocumentVersion, document=document, number=number)
    return _file_response(version, document)


def _act(request, pk, action):
    document = get_object_or_404(Document, pk=pk)
    try:
        message = action(document)
    except services.DocumentError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, message)
    return redirect("document_detail", pk=pk)


def _require_known(request, pk):
    document, holds, history = _visible_document(request, pk)
    return document


@login_required
@require_POST
def document_revise(request, pk):
    _require_known(request, pk)
    form = RevisionForm(request.POST, request.FILES)
    if not form.is_valid():
        _flash_form_errors(request, form)
        return redirect("document_detail", pk=pk)

    def action(document):
        version = services.add_revision(document, request.user, form.cleaned_data["file"], form.cleaned_data["note"])
        return f"Yeni versiyon yüklendi ({version.label})."

    return _act(request, pk, action)


@sensitive_post_parameters("password")
@login_required
@require_POST
def document_sign(request, pk):
    _require_known(request, pk)
    form = SignForm(request.POST, request.FILES)
    if not form.is_valid():
        _flash_form_errors(request, form)
        return redirect("document_detail", pk=pk)
    document = get_object_or_404(Document, pk=pk)
    try:
        version = services.sign_document(
            document,
            request.user,
            form.cleaned_data["password"],
            form.cleaned_data["file"],
            form.cleaned_data["note"],
        )
    except services.WrongPassword as error:
        response = register_password_failure(request, "imza şifresi")
        if response:
            return response
    except services.DocumentError as error:
        messages.error(request, str(error))
    else:
        reset_password_failures(request.user)
        messages.success(request, f"Belge imzalandı ({version.label}).")
    return redirect("document_detail", pk=pk)


@login_required
@require_POST
def document_forward(request, pk):
    document = _require_known(request, pk)
    form = ForwardForm(request.POST, document=document, unit=request.user)
    if not form.is_valid():
        _flash_form_errors(request, form)
        return redirect("document_detail", pk=pk)
    data = form.cleaned_data

    def action(locked):
        services.forward_document(locked, request.user, data["target"], data["note"])
        return f"Belge {data['target']} birimine gönderildi."

    return _act(request, pk, action)


@login_required
@require_POST
def document_return(request, pk):
    _require_known(request, pk)
    form = ReturnForm(request.POST)
    if not form.is_valid():
        _flash_form_errors(request, form)
        return redirect("document_detail", pk=pk)

    def action(document):
        locked = services.return_document(document, request.user, form.cleaned_data["note"])
        return f"Belge {locked.current_unit} birimine iade edildi."

    return _act(request, pk, action)


@admin_required
@require_POST
def document_reassign(request, pk):
    document = get_object_or_404(Document.objects.select_related("flow"), pk=pk)
    form = ReassignForm(request.POST, document=document)
    if not form.is_valid():
        _flash_form_errors(request, form)
        return redirect("document_detail", pk=pk)

    def action(locked):
        services.reassign_document(locked, request.user, form.cleaned_data["target"], form.cleaned_data["note"])
        return f"Belge {form.cleaned_data['target']} birimine aktarıldı."

    return _act(request, pk, action)


@login_required
@require_POST
def document_complete(request, pk):
    _require_known(request, pk)

    def action(document):
        services.complete_document(document, request.user)
        return "Belge tamamlandı."

    return _act(request, pk, action)


@login_required
def document_sent(request):
    unit = request.user
    touched = Movement.objects.filter(Q(from_unit=unit) | Q(to_unit=unit)).values("document_id")
    documents = (
        Document.objects.filter(Q(created_by=unit) | Q(pk__in=touched))
        .select_related("flow", "current_unit")
        .with_latest_number()
        .order_by("-updated_at", "-id")
    )
    page = Paginator(documents, DOCUMENTS_PER_PAGE).get_page(request.GET.get("page"))
    return render(
        request,
        "documents/document_sent.html",
        {"page": page, "filter_params": _paged_params(request)},
    )


def _filtered_documents(request):
    """Tüm Belgeler süzgeçleri; liste ve Excel dışa aktarma aynı kuralı kullanır."""
    documents = (
        Document.objects.select_related("flow", "current_unit", "created_by")
        .with_latest_number()
        .with_waiting_since()
        .order_by("-updated_at", "-id")
    )
    query = request.GET.get("q", "").strip()
    status = request.GET.get("durum", "")
    flow_id = request.GET.get("akis", "")
    unit_id = request.GET.get("birim", "")
    if query:
        documents = documents.filter(reference__icontains=query)
    if status in Document.Status.values:
        documents = documents.filter(status=status)
    else:
        status = ""
    if flow_id.isascii() and flow_id.isdigit() and len(flow_id) <= MAX_ID_DIGITS:
        documents = documents.filter(flow_id=int(flow_id))
    else:
        flow_id = ""
    if unit_id.isascii() and unit_id.isdigit() and len(unit_id) <= MAX_ID_DIGITS:
        documents = documents.filter(current_unit_id=int(unit_id))
    else:
        unit_id = ""
    overdue_only = request.GET.get("geciken") == "1"
    if overdue_only:
        documents = documents.overdue()
    state = {
        "query": query,
        "status": status,
        "flow_id": flow_id,
        "unit_id": unit_id,
        "overdue_only": overdue_only,
    }
    return documents, state


@admin_required
def document_all(request):
    documents, state = _filtered_documents(request)
    page = Paginator(documents, DOCUMENTS_PER_PAGE).get_page(request.GET.get("page"))
    return render(
        request,
        "documents/document_all.html",
        {
            "page": page,
            **state,
            "overdue_days": settings.OVERDUE_DAYS,
            "statuses": Document.Status.choices,
            "flows": Flow.objects.only("id", "name"),
            "units": Unit.objects.only("id", "username", "display_name").order_by("display_name", "username"),
            "filter_params": _paged_params(request),
        },
    )


def _download_response(content, filename, content_type):
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = content_disposition_header(True, filename)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@admin_required
@require_GET
def document_all_export(request):
    documents, _ = _filtered_documents(request)
    rows = list(documents[: EXPORT_MAX_ROWS + 1])
    if len(rows) > EXPORT_MAX_ROWS:
        messages.error(
            request,
            f"Süzgece uyan belge sayısı {EXPORT_MAX_ROWS} satır sınırını aşıyor; "
            "dışa aktarmak için süzgeci daraltın.",
        )
        params = _paged_params(request)
        return redirect(f"{reverse('document_all')}?{params}" if params else reverse("document_all"))
    stamp = timezone.localtime().strftime("%Y%m%d_%H%M")
    return _download_response(
        exports.document_list_workbook(rows), f"belgeler_{stamp}.xlsx", exports.XLSX_CONTENT_TYPE
    )


def _history_document(request, pk):
    document, holds, history = _visible_document(request, pk)
    if not history:
        raise PermissionDenied
    versions = list(document.versions.select_related("created_by").order_by("-number"))
    movements = list(
        document.movements.select_related("from_unit", "to_unit", "version", "actor").order_by("id")
    )
    return document, services.build_timeline(document, versions, movements)


@login_required
@require_GET
def document_export_xlsx(request, pk):
    document, timeline = _history_document(request, pk)
    return _download_response(
        exports.document_history_workbook(document, timeline),
        exports.export_filename(document.reference, "gecmis.xlsx"),
        exports.XLSX_CONTENT_TYPE,
    )


@login_required
@require_GET
def document_print(request, pk):
    document, timeline = _history_document(request, pk)
    response = render(
        request,
        "documents/document_print.html",
        {
            "document": document,
            "timeline": timeline,
            "total_duration": exports.total_duration_text(document, timezone.now()),
            "printed_at": timezone.now(),
        },
    )
    response["Cache-Control"] = "private, no-store"
    return response


def _track_steps(document, movements):
    """Belgenin uğradığı birimler sırayla: başlatan birim, ardından her hareketin alıcısı."""
    path = [document.created_by] + [movement.to_unit for movement in movements]
    steps = [{"unit": unit, "current": False, "ellipsis": False} for unit in path]
    steps[-1]["current"] = True
    if len(steps) > TRACK_STEPS_SHOWN:
        steps = steps[:1] + [{"unit": None, "current": False, "ellipsis": True}] + steps[-(TRACK_STEPS_SHOWN - 2) :]
    return steps


@login_required
def document_tracking(request):
    unit = request.user
    if not (
        Flow.objects.filter(start_unit=unit, is_active=True).exists()
        or Document.objects.filter(created_by=unit).exists()
    ):
        raise PermissionDenied
    status = request.GET.get("durum", "")
    documents = (
        Document.objects.filter(created_by=unit)
        .select_related("flow", "current_unit", "created_by")
        .with_waiting_since()
        .order_by("-updated_at", "-id")
    )
    if status in Document.Status.values:
        documents = documents.filter(status=status)
    else:
        status = ""
    page = Paginator(documents, DOCUMENTS_PER_PAGE).get_page(request.GET.get("page"))
    rows = list(page.object_list)
    moves = defaultdict(list)
    if rows:
        for movement in (
            Movement.objects.filter(document__in=rows).select_related("to_unit").order_by("id")
        ):
            moves[movement.document_id].append(movement)
    for document in rows:
        document_moves = moves[document.pk]
        document.last_move = document_moves[-1] if document_moves else None
        document.steps = _track_steps(document, document_moves)
    page.object_list = rows
    return render(
        request,
        "documents/document_tracking.html",
        {
            "page": page,
            "status": status,
            "statuses": Document.Status.choices,
            "filter_params": _paged_params(request),
        },
    )


@login_required
@require_POST
def notification_read(request, pk):
    notification = get_object_or_404(Notification, pk=pk, recipient=request.user)
    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=["is_read"])
    return redirect("inbox")


@login_required
@require_POST
def notification_read_all(request):
    count = Notification.objects.filter(recipient=request.user, is_read=False).update(is_read=True)
    if count:
        messages.success(request, "Tüm bildirimler okundu olarak işaretlendi.")
    return redirect("inbox")
