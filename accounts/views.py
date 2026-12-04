import logging

from django.contrib import messages
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.views import PasswordChangeView
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import ProtectedError, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy

from .forms import NO_ADMIN_LEFT_MESSAGE, UnitCreateForm, UnitUpdateForm, an_active_admin_remains
from .models import DELETE_ADVICE, Unit, deletion_blockers
from .permissions import admin_required
from .security import register_password_failure, reset_password_failures

UNITS_PER_PAGE = 25
logger = logging.getLogger(__name__)


def ensure_can_manage(editor, unit):
    if unit.is_superuser and not editor.is_superuser:
        raise PermissionDenied


@admin_required
def unit_list(request):
    units = Unit.objects.order_by("display_name", "username")
    kind = request.GET.get("tur", "")
    query = request.GET.get("q", "").strip()
    if kind in Unit.Kind.values:
        units = units.filter(kind=kind)
    else:
        kind = ""
    if query:
        units = units.filter(Q(username__icontains=query) | Q(display_name__icontains=query))
    page = Paginator(units, UNITS_PER_PAGE).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(
        request,
        "accounts/unit_list.html",
        {
            "page": page,
            "kind": kind,
            "query": query,
            "kinds": Unit.Kind.choices,
            "filter_params": params.urlencode(),
        },
    )


@admin_required
def unit_create(request):
    form = UnitCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        unit = form.save()
        messages.success(request, f"“{unit}” birimi oluşturuldu.")
        return redirect("unit_list")
    return render(request, "accounts/unit_form.html", {"form": form, "unit": None})


@admin_required
def unit_update(request, pk):
    unit = get_object_or_404(Unit, pk=pk)
    ensure_can_manage(request.user, unit)
    form = UnitUpdateForm(request.POST or None, instance=unit, editor=request.user)
    if request.method == "POST" and form.is_valid() and form.save_keeping_an_admin():
        messages.success(request, f"“{unit}” birimi güncellendi.")
        return redirect("unit_list")
    return render(request, "accounts/unit_form.html", {"form": form, "unit": unit})


@admin_required
def unit_delete(request, pk):
    unit = get_object_or_404(Unit, pk=pk)
    ensure_can_manage(request.user, unit)
    if request.method == "POST":
        blockers = _delete_locked(request, pk)
        if blockers is None:
            return redirect("unit_list")
    else:
        blockers = _delete_blockers(request, unit)
    return render(
        request,
        "accounts/unit_confirm_delete.html",
        {"unit": unit, "blockers": blockers, "advice": DELETE_ADVICE},
    )


def _delete_blockers(request, unit):
    if unit.pk == request.user.pk:
        return ["Kendi hesabınızı silemezsiniz."]
    blockers = deletion_blockers(unit)
    if not blockers and not an_active_admin_remains(unit.pk, False, False):
        blockers = [NO_ADMIN_LEFT_MESSAGE]
    return blockers


def _delete_locked(request, pk):
    """Kilit altında yeniden denetleyip siler; silinemiyorsa nedenleri, silindiyse None döndürür."""
    try:
        with transaction.atomic():
            rows = list(
                Unit.objects.select_for_update()
                .filter(Q(pk=pk) | Q(kind=Unit.Kind.ADMIN) | Q(is_superuser=True))
                .order_by("pk")
            )
            locked = next((row for row in rows if row.pk == pk), None)
            if locked is None:
                messages.error(request, "Birim bulunamadı; zaten silinmiş olabilir.")
                return None
            ensure_can_manage(request.user, locked)
            blockers = _delete_blockers(request, locked)
            if blockers:
                return blockers
            username, label = locked.username, str(locked)
            locked.delete()
    except ProtectedError:
        return ["Birime bağlı kayıtlar var."]
    logger.info("Birim silindi: %s (silen yönetici: %s)", username, request.user.username)
    messages.success(request, f"“{label}” birimi silindi.")
    return None


@admin_required
def unit_set_password(request, pk):
    unit = get_object_or_404(Unit, pk=pk)
    if unit.pk == request.user.pk:
        return redirect("password_change")
    ensure_can_manage(request.user, unit)
    form = SetPasswordForm(unit, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"“{unit}” birimi için yeni şifre belirlendi.")
        return redirect("unit_list")
    return render(request, "accounts/unit_password.html", {"form": form, "unit": unit})


class UnitPasswordChangeView(PasswordChangeView):
    template_name = "registration/password_change_form.html"
    success_url = reverse_lazy("inbox")

    def form_valid(self, form):
        response = super().form_valid(form)
        reset_password_failures(self.request.user)
        messages.success(self.request, "Şifreniz değiştirildi.")
        return response

    def form_invalid(self, form):
        if form.has_error("old_password", code="password_incorrect"):
            response = register_password_failure(self.request, "eski şifre")
            if response:
                return response
        return super().form_invalid(form)
