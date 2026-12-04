from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.db.models import F
from django.shortcuts import redirect

from .models import Unit


def reset_password_failures(unit):
    Unit.objects.filter(pk=unit.pk, password_failures__gt=0).update(password_failures=0)


def reset_failures_on_login(sender, user, **kwargs):
    reset_password_failures(user)


def register_password_failure(request, wrong_input):
    """Yanlış şifre denemesini birim başına atomik olarak sayar.

    Sınıra ulaşılmışsa sayacı sıfırlar, oturumu kapatır ve giriş sayfasına yönlendirme
    döndürür; ulaşılmamışsa kalan hak mesajını ekler ve None döndürür.
    """
    unit_pk = request.user.pk
    Unit.objects.filter(pk=unit_pk).update(password_failures=F("password_failures") + 1)
    failures = Unit.objects.values_list("password_failures", flat=True).get(pk=unit_pk)
    limit = settings.SIGN_MAX_FAILURES
    if failures >= limit:
        Unit.objects.filter(pk=unit_pk).update(password_failures=0)
        logout(request)
        messages.error(
            request,
            f"Art arda çok sayıda yanlış {wrong_input} girildiği için oturumunuz kapatıldı. "
            "Devam etmek için yeniden giriş yapın.",
        )
        return redirect("login")
    messages.error(request, f"Şifre hatalı. Kalan deneme hakkı: {limit - failures}.")
    return None
