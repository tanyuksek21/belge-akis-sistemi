from django.contrib import admin

from .models import Flow, FlowTransition


class FlowTransitionInline(admin.TabularInline):
    model = FlowTransition
    extra = 0


@admin.register(Flow)
class FlowAdmin(admin.ModelAdmin):
    list_display = ("name", "start_unit", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name",)
    inlines = [FlowTransitionInline]
    filter_horizontal = ("units",)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        flow = form.instance
        flow.units.add(flow.start_unit)
        flow.prune_transitions()
