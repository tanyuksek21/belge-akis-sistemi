from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.shortcuts import render

from accounts.permissions import admin_required
from documents.models import Document, Movement, Notification

from .dashboard import dashboard_data

NOTIFICATIONS_SHOWN = 50


@login_required
def inbox(request):
    unit = request.user
    documents = list(
        Document.objects.filter(current_unit=unit, status=Document.Status.ACTIVE)
        .select_related("flow")
        .with_latest_number()
        .with_waiting_since()
        .order_by("-updated_at", "-id")
    )
    received = {}
    if documents:
        arrivals = (
            Movement.objects.filter(document__in=documents, to_unit=unit)
            .select_related("from_unit", "actor")
            .order_by("id")
        )
        received = {movement.document_id: movement for movement in arrivals}
    for document in documents:
        arrival = received.get(document.pk)
        document.received_from = arrival.from_unit if arrival else None
        document.arrival_kind = arrival.kind if arrival else None
        document.arrival_actor = arrival.actor if arrival else None
        document.received_at = arrival.created_at if arrival else document.created_at
    notifications = list(
        Notification.objects.filter(recipient=unit, is_read=False).select_related("document")[
            :NOTIFICATIONS_SHOWN
        ]
    )
    return render(
        request,
        "core/inbox.html",
        {
            "documents": documents,
            "notifications": notifications,
            "notifications_shown": NOTIFICATIONS_SHOWN,
        },
    )


@admin_required
def dashboard(request):
    context = dashboard_data()
    context["overdue_days"] = settings.OVERDUE_DAYS
    return render(request, "core/dashboard.html", context)
