from collections import defaultdict

from django import forms
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q

from .models import UNIT_ORDERING, FlowTransition, Flow

Unit = get_user_model()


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
        units = Unit.objects.filter(is_active=True)
        if self.instance.pk:
            units = Unit.objects.filter(
                Q(is_active=True) | Q(flows=self.instance) | Q(pk=self.instance.start_unit_id)
            ).distinct()
        units = units.order_by(*UNIT_ORDERING)
        for name in ("start_unit", "units"):
            self.fields[name].queryset = units
            self.fields[name].label_from_instance = unit_label
        self.fields["start_unit"].empty_label = "Birim seçin"
        self.fields["units"].required = False

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("start_unit")
        units = cleaned.get("units")
        if start and units is not None and start not in units:
            cleaned["units"] = units | Unit.objects.filter(pk=start.pk)
        return cleaned

    def save(self, commit=True):
        flow = super().save(commit=False)
        if flow.pk is None and self.creator is not None:
            flow.created_by = self.creator
        if commit:
            with transaction.atomic():
                flow.save()
                self.save_m2m()
                flow.prune_transitions()
        return flow


class FlowTransitionsForm(forms.Form):
    def __init__(self, flow, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.flow = flow
        self.participants = list(flow.units.order_by(*UNIT_ORDERING))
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
        desired = {
            (unit.pk, target)
            for unit in self.participants
            for target in self.cleaned_data[self.field_name(unit.pk)]
        }
        with transaction.atomic():
            current = {
                (from_id, to_id): pk
                for pk, from_id, to_id in self.flow.transitions.values_list(
                    "pk", "from_unit_id", "to_unit_id"
                )
            }
            stale = [pk for pair, pk in current.items() if pair not in desired]
            if stale:
                self.flow.transitions.filter(pk__in=stale).delete()
            FlowTransition.objects.bulk_create(
                FlowTransition(flow=self.flow, from_unit_id=from_id, to_unit_id=to_id)
                for from_id, to_id in sorted(desired - current.keys())
            )
