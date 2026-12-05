from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Min, Q
from django.utils import timezone

from documents.durations import humanize_duration
from documents.models import Document
from flows.models import Flow

LONGEST_WAITING_SHOWN = 10


def dashboard_data(now=None):
    """Yönetici paneli sayıları. Tümü veritabanı toplulaştırmasıdır; belge sayısıyla sorgu sayısı büyümez."""
    now = now or timezone.now()
    limit = now - timedelta(days=settings.OVERDUE_DAYS)
    active, completed = Q(status=Document.Status.ACTIVE), Q(status=Document.Status.COMPLETED)
    week, month = now - timedelta(days=7), now - timedelta(days=30)
    duration = ExpressionWrapper(F("completed_at") - F("created_at"), output_field=DurationField())

    totals = Document.objects.aggregate(
        active=Count("pk", filter=active),
        completed=Count("pk", filter=completed),
        opened_7=Count("pk", filter=Q(created_at__gte=week)),
        opened_30=Count("pk", filter=Q(created_at__gte=month)),
        completed_7=Count("pk", filter=completed & Q(completed_at__gte=week)),
        completed_30=Count("pk", filter=completed & Q(completed_at__gte=month)),
        average=Avg(duration, filter=completed & Q(completed_at__isnull=False)),
    )
    totals["average_text"] = humanize_duration(totals["average"]) if totals["average"] is not None else "—"
    waiting = Document.objects.filter(active).with_waiting_since()
    totals["overdue"] = waiting.filter(waiting_since__lt=limit).count()

    per_unit = list(
        waiting.order_by()
        .values("current_unit")
        .annotate(
            count=Count("pk"),
            overdue=Count("pk", filter=Q(waiting_since__lt=limit)),
            oldest=Min("waiting_since"),
        )
        .order_by("oldest", "current_unit")
    )
    names = get_user_model().objects.in_bulk([row["current_unit"] for row in per_unit])
    for row in per_unit:
        row["unit"] = names[row["current_unit"]]
        row["oldest_text"] = humanize_duration(max(now - row["oldest"], timedelta(0)))
    most = max((row["count"] for row in per_unit), default=0)
    for row in per_unit:
        row["max"] = most

    flows = list(
        Flow.objects.annotate(
            active_count=Count("documents", filter=Q(documents__status=Document.Status.ACTIVE)),
            completed_count=Count("documents", filter=Q(documents__status=Document.Status.COMPLETED)),
        ).order_by("name")
    )
    longest = list(
        waiting.select_related("flow", "current_unit").order_by("waiting_since", "pk")[:LONGEST_WAITING_SHOWN]
    )
    return {"totals": totals, "per_unit": per_unit, "flows": flows, "longest": longest}
