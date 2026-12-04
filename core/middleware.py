from django.conf import settings
from django.http import HttpResponse


class RequestSizeLimitMiddleware:
    """Gövdeyi okumadan, bildirilen boyutu aşan istekleri reddeder."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        declared = request.META.get("CONTENT_LENGTH", "").strip()
        if declared:
            if not (declared.isascii() and declared.isdigit()):
                return self.plain("Geçersiz istek.", 400)
            if int(declared) > (settings.MAX_UPLOAD_MB + 1) * 1024 * 1024:
                return self.plain(
                    f"İstek çok büyük; en fazla {settings.MAX_UPLOAD_MB} MB dosya yüklenebilir.", 413
                )
        return self.get_response(request)

    @staticmethod
    def plain(text, status):
        return HttpResponse(text, status=status, content_type="text/plain; charset=utf-8")
