from collections import defaultdict

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

UNIT_ORDERING = ("display_name", "username")


def unit_sort_key(unit):
    return (unit.display_name or "", unit.username)


class Flow(models.Model):
    name = models.CharField("Akış adı", max_length=200, unique=True)
    description = models.TextField("Açıklama", blank=True)
    start_unit = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Başlangıç birimi",
        on_delete=models.PROTECT,
        related_name="started_flows",
    )
    units = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        verbose_name="Katılımcı birimler",
        related_name="flows",
        blank=True,
    )
    is_active = models.BooleanField("Aktif", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Oluşturan",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_flows",
    )
    created_at = models.DateTimeField("Oluşturulma", auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Akış"
        verbose_name_plural = "Akışlar"

    def __str__(self):
        return self.name

    def allowed_targets(self, unit):
        unit_model = self.units.model
        return unit_model.objects.filter(
            incoming_transitions__flow=self,
            incoming_transitions__from_unit=unit,
        ).order_by(*UNIT_ORDERING)

    def can_send(self, from_unit, to_unit):
        return self.transitions.filter(from_unit=from_unit, to_unit=to_unit).exists()

    def unreachable_units(self):
        edges = defaultdict(set)
        for from_id, to_id in self.transitions.values_list("from_unit_id", "to_unit_id"):
            edges[from_id].add(to_id)
        reached = {self.start_unit_id}
        stack = [self.start_unit_id]
        while stack:
            for target in edges[stack.pop()]:
                if target not in reached:
                    reached.add(target)
                    stack.append(target)
        return self.units.exclude(pk__in=reached).order_by(*UNIT_ORDERING)

    def units_without_return_path(self):
        forward = defaultdict(set)
        backward = defaultdict(set)
        for from_id, to_id in self.transitions.values_list("from_unit_id", "to_unit_id"):
            forward[from_id].add(to_id)
            backward[to_id].add(from_id)

        def reach(edges):
            seen = {self.start_unit_id}
            stack = [self.start_unit_id]
            while stack:
                for other in edges[stack.pop()]:
                    if other not in seen:
                        seen.add(other)
                        stack.append(other)
            return seen

        stranded = reach(forward) - reach(backward)
        return self.units.filter(pk__in=stranded).order_by(*UNIT_ORDERING)

    def transition_map(self):
        targets = defaultdict(list)
        sources = {}
        rows = self.transitions.select_related("from_unit", "to_unit")
        for transition in rows:
            sources[transition.from_unit_id] = transition.from_unit
            targets[transition.from_unit_id].append(transition.to_unit)
        return [
            (sources[pk], sorted(targets[pk], key=unit_sort_key))
            for pk in sorted(sources, key=lambda pk: unit_sort_key(sources[pk]))
        ]

    def prune_transitions(self):
        member_ids = self.units.values("pk")
        self.transitions.exclude(from_unit__in=member_ids, to_unit__in=member_ids).delete()


class FlowTransition(models.Model):
    flow = models.ForeignKey(
        Flow, verbose_name="Akış", on_delete=models.CASCADE, related_name="transitions"
    )
    from_unit = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Gönderen birim",
        on_delete=models.CASCADE,
        related_name="outgoing_transitions",
    )
    to_unit = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Alıcı birim",
        on_delete=models.CASCADE,
        related_name="incoming_transitions",
    )

    class Meta:
        verbose_name = "Geçiş"
        verbose_name_plural = "Geçişler"
        constraints = [
            models.UniqueConstraint(
                fields=["flow", "from_unit", "to_unit"], name="flows_unique_transition"
            ),
            models.CheckConstraint(
                condition=~Q(from_unit=F("to_unit")), name="flows_no_self_transition"
            ),
        ]

    def __str__(self):
        return f"{self.from_unit} → {self.to_unit}"

    def clean(self):
        super().clean()
        if self.from_unit_id and self.from_unit_id == self.to_unit_id:
            raise ValidationError("Bir birim belgeyi kendisine gönderemez.")
        if self.flow_id and self.from_unit_id and self.to_unit_id:
            member_ids = set(
                self.flow.units.filter(pk__in=[self.from_unit_id, self.to_unit_id]).values_list(
                    "pk", flat=True
                )
            )
            errors = {}
            if self.from_unit_id not in member_ids:
                errors["from_unit"] = "Bu birim akışın katılımcısı değil."
            if self.to_unit_id not in member_ids:
                errors["to_unit"] = "Bu birim akışın katılımcısı değil."
            if errors:
                raise ValidationError(errors)
