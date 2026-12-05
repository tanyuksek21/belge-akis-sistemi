from django.contrib import messages
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render

from accounts.permissions import admin_required
from documents.models import Document

from .diagram import build_flow_diagram
from .forms import FlowForm, FlowTransitionsForm, UnitGoneError
from .models import Flow


def flow_deletion_blocker(flow):
    """Akış silinemiyorsa nedenini (Türkçe metin), silinebiliyorsa None döndürür."""
    count = Document.objects.filter(flow=flow).count()
    if count:
        return (
            f"Bu akışa ait {count} belge bulunduğu için akış silinemez. "
            "Yeni belge açılmasını engellemek için akışı pasife alabilirsiniz."
        )
    return None


@admin_required
def flow_list(request):
    flows = Flow.objects.select_related("start_unit").annotate(unit_count=Count("units"))
    return render(request, "flows/flow_list.html", {"flows": flows})


@admin_required
def flow_create(request):
    form = FlowForm(request.POST or None, creator=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            flow = form.save()
        except UnitGoneError as error:
            messages.error(request, error.message)
        else:
            messages.success(request, "Akış oluşturuldu. Şimdi geçişleri tanımlayın.")
            return redirect("flow_transitions", pk=flow.pk)
    return render(request, "flows/flow_form.html", {"form": form, "flow": None})


@admin_required
def flow_update(request, pk):
    flow = get_object_or_404(Flow, pk=pk)
    form = FlowForm(request.POST or None, instance=flow, creator=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            form.save()
        except UnitGoneError as error:
            messages.error(request, error.message)
        else:
            messages.success(request, "Temel bilgiler kaydedildi.")
            return redirect("flow_transitions", pk=flow.pk)
    return render(request, "flows/flow_form.html", {"form": form, "flow": flow})


@admin_required
def flow_transitions(request, pk):
    flow = get_object_or_404(Flow.objects.select_related("start_unit"), pk=pk)
    form = FlowTransitionsForm(flow, request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            form.save()
        except UnitGoneError as error:
            messages.error(request, error.message)
        else:
            messages.success(request, "Geçişler kaydedildi.")
            return redirect("flow_transitions", pk=flow.pk)
    summary = flow.transition_map()
    inactive_units = [unit for unit in form.participants if not unit.is_active]
    context = {
        "flow": flow,
        "form": form,
        "summary": summary,
        "unreachable": list(flow.unreachable_units()),
        "no_return": list(flow.units_without_return_path()),
        "inactive_units": inactive_units,
        "start_inactive": not flow.start_unit.is_active,
        "start_has_no_exit": all(unit.pk != flow.start_unit_id for unit, _ in summary),
        "diagram": build_flow_diagram(flow),
    }
    return render(request, "flows/flow_transitions.html", context)


@admin_required
def flow_delete(request, pk):
    flow = get_object_or_404(Flow.objects.select_related("start_unit"), pk=pk)
    blocker = flow_deletion_blocker(flow)
    if request.method == "POST":
        if blocker:
            messages.error(request, blocker)
        else:
            flow.delete()
            messages.success(request, f"“{flow.name}” akışı silindi.")
        return redirect("flow_list")
    return render(request, "flows/flow_confirm_delete.html", {"flow": flow, "blocker": blocker})
