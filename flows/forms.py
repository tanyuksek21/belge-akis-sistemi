from collections import defaultdict

from django import forms
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q

from .models import UNIT_ORDERING, Flow, FlowTransition, unit_sort_key

Unit = get_user_model()


class UnitGoneError(Exception):
    """Kayıt sırasında ilgili birimlerden biri silinmiş."""

    message = "Birimlerden biri bu sırada silinmiş; sayfayı yenileyip yeniden deneyin."


def lock_units(unit_ids):
    """Birim satırlarını pk sırasıyla kilitler (kilitlenmeyi önlemek için); biri yoksa UnitGoneError."""
    wanted = {pk for pk in unit_ids if pk is not None}
    found = set(
        Unit.objects.select_for_update(of=("self",)).filter(pk__in=wanted).order_by("pk").values_list("pk", flat=True)
    )
    if found != wanted:
        raise UnitGoneError()


def unit_label(unit):
    return f"{unit} ({unit.username})"


class FlowForm(forms.ModelForm):
    class Meta:
        model = Flow
        fields = ("name", "description", "start_unit", "units", "is_active")
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "units": forms.CheckboxSelectMultiple,
        }
        help_texts = {
            "units": "Başlangıç birimi her zaman katılımcıdır; seçilmese de eklenir.",
        }

    def __init__(self, *args, creator=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.creator = creator
        start_choices = Unit.objects.filter(is_active=True)
        unit_choices = start_choices
        if self.instance.pk:
            member_ids = self.instance.units.values("pk")
            start_choices = Unit.objects.filter(
                Q(is_active=True) | Q(pk=self.instance.start_unit_id)
            )
            unit_choices = Unit.objects.filter(
                Q(is_active=True) | Q(pk__in=member_ids) | Q(pk=self.instance.start_unit_id)
            )
        self.fields["start_unit"].queryset = start_choices.order_by(*UNIT_ORDERING)
        self.fields["units"].queryset = unit_choices.order_by(*UNIT_ORDERING)
        for name in ("start_unit", "units"):
            self.fields[name].label_from_instance = unit_label
        self.fields["start_unit"].empty_label = "Birim seçin"
        self.fields["units"].required = False

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("start_unit")
        units = cleaned.get("units")
        if start and units is not None and start not in units:
            cleaned["units"] = [*units, start]
        return cleaned

    def save(self, commit=True):
        flow = super().save(commit=False)
        if flow.pk is None and self.creator is not None:
            flow.created_by = self.creator
        if commit:
            with transaction.atomic():
                if flow.pk:
                    Flow.objects.select_for_update().get(pk=flow.pk)
                lock_units(
                    {flow.start_unit_id, *(unit.pk for unit in self.cleaned_data.get("units", []))}
                )
                flow.save()
                self.save_m2m()
                flow.prune_transitions()
        return flow


class FlowTransitionsForm(forms.Form):
    def __init__(self, flow, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.flow = flow
        self.participants = sorted(flow.units.all(), key=unit_sort_key)
        existing = defaultdict(list)
        for from_id, to_id in flow.transitions.values_list("from_unit_id", "to_unit_id"):
            existing[from_id].append(to_id)
        for unit in self.participants:
            self.fields[self.field_name(unit.pk)] = forms.TypedMultipleChoiceField(
                label=str(unit),
                required=False,
                coerce=int,
                choices=[(other.pk, str(other)) for other in self.participants if other.pk != unit.pk],
                initial=existing[unit.pk],
                widget=forms.CheckboxSelectMultiple,
            )

    @staticmethod
    def field_name(unit_pk):
        return f"to_{unit_pk}"

    @property
    def rows(self):
        return [(unit, self[self.field_name(unit.pk)]) for unit in self.participants]

    def save(self):
        with transaction.atomic():
            Flow.objects.select_for_update().get(pk=self.flow.pk)
            member_ids = set(self.flow.units.values_list("pk", flat=True))
            desired = {
                (unit.pk, target)
                for unit in self.participants
                if unit.pk in member_ids
                for target in self.cleaned_data.get(self.field_name(unit.pk), [])
                if target in member_ids and target != unit.pk
            }
            current = {
                (from_id, to_id): pk
                for pk, from_id, to_id in self.flow.transitions.values_list(
                    "pk", "from_unit_id", "to_unit_id"
                )
            }
            lock_units({unit_id for pair in desired for unit_id in pair})
            stale = [pk for pair, pk in current.items() if pair not in desired]
            if stale:
                self.flow.transitions.filter(pk__in=stale).delete()
            FlowTransition.objects.bulk_create(
                [
                    FlowTransition(flow=self.flow, from_unit_id=from_id, to_unit_id=to_id)
                    for from_id, to_id in sorted(desired - current.keys())
                ],
                ignore_conflicts=True,
            )
