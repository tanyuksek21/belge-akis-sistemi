from django.conf import settings
from django.contrib.staticfiles import finders


def _static_exists(name):
    return bool(name) and finders.find(name) is not None


def branding(request):
    logo = settings.BRAND_LOGO
    favicon = settings.BRAND_FAVICON
    return {
        "brand_logo": logo if _static_exists(logo) else None,
        "brand_favicon": favicon if _static_exists(favicon) else None,
    }
