from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.db.models import Count, Exists, OuterRef, Subquery

from documents.models import Document, Notification
from flows.models import Flow


def _static_exists(name):
    return bool(name) and finders.find(name) is not None


def branding(request):
    logo = settings.BRAND_LOGO
    favicon = settings.BRAND_FAVICON
    return {
        "brand_logo": logo if _static_exists(logo) else None,
        "brand_favicon": favicon if _static_exists(favicon) else None,
    }


def navigation(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    row = (
        get_user_model()
        .objects.filter(pk=user.pk)
        .annotate(
            unread=Subquery(
                Notification.objects.filter(recipient=OuterRef("pk"), is_read=False)
                .values("recipient")
                .annotate(total=Count("pk"))
                .values("total")
            ),
            starts_flows=Exists(Flow.objects.filter(start_unit=OuterRef("pk"), is_active=True)),
            started_documents=Exists(Document.objects.filter(created_by=OuterRef("pk"))),
        )
        .values("unread", "starts_flows", "started_documents")
        .first()
    )
    return {
        "unread_notification_count": (row["unread"] or 0) if row else 0,
        "can_start_documents": bool(row and row["starts_flows"]),
        "can_track_documents": bool(row and (row["starts_flows"] or row["started_documents"])),
    }
