from django import forms
from django.contrib.auth.forms import BaseUserCreationForm
from django.db import transaction
from django.db.models import Q

from .models import Unit, deactivation_blocker


NO_ADMIN_LEFT_MESSAGE = "Bu değişiklikten sonra sistemde aktif yönetici kalmayacağı için kaydedilemedi."


def an_active_admin_remains(pk, is_active, is_admin):
    """`pk` numaralı birim verilen duruma getirildikten sonra en az bir aktif yönetici kalıyor mu?"""
    admins = Unit.objects.filter(Q(kind=Unit.Kind.ADMIN) | Q(is_superuser=True), is_active=True)
    others = set(admins.values_list("pk", flat=True)) - {pk}
    return bool(others) or (is_active and is_admin)


class DeactivationGuardMixin:
    def clean_is_active(self):
        is_active = self.cleaned_data["is_active"]
        if self.instance.pk and self.instance.is_active and not is_active:
            blocker = deactivation_blocker(self.instance)
            if blocker:
                raise forms.ValidationError(blocker)
        return is_active

    def locked_deactivation_blocker(self, locked_unit):
        """Kilitli birim satırı üzerinden pasife alma engelini yeniden denetler."""
        if locked_unit.is_active and not self.cleaned_data.get("is_active", True):
            return deactivation_blocker(locked_unit)
        return None


class UnitCreateForm(BaseUserCreationForm):
    class Meta:
        model = Unit
        fields = ("username", "display_name", "kind")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["display_name"].required = True
        self.fields["password1"].label = "Şifre"
        self.fields["password2"].label = "Şifre (tekrar)"

    def clean_username(self):
        username = self.cleaned_data["username"]
        if Unit.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError(
                "Bu kullanıcı adı (büyük/küçük harf farkı gözetilmeden) zaten kullanılıyor."
            )
        return username


class UnitUpdateForm(DeactivationGuardMixin, forms.ModelForm):
    class Meta:
        model = Unit
        fields = ("display_name", "kind", "is_active")
        labels = {"is_active": "Aktif"}

    def __init__(self, *args, editor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["display_name"].required = True
        self.is_self = editor is not None and editor.pk == self.instance.pk
        if self.is_self:
            for name in ("kind", "is_active"):
                self.fields[name].disabled = True
            self.fields["kind"].help_text = "Kendi hesabınızın türünü değiştiremezsiniz."
            self.fields["is_active"].help_text = "Kendi hesabınızı pasife alamazsınız."

    def save_keeping_an_admin(self):
        """Kaydeder; kayıttan sonra aktif yönetici kalmayacaksa kaydetmez ve False döndürür."""
        with transaction.atomic():
            rows = list(
                Unit.objects.select_for_update()
                .filter(Q(pk=self.instance.pk) | Q(kind=Unit.Kind.ADMIN) | Q(is_superuser=True))
                .order_by("pk")
            )
            locked = next(row for row in rows if row.pk == self.instance.pk)
            blocker = self.locked_deactivation_blocker(locked)
            if blocker:
                self.add_error("is_active", blocker)
                return False
            updated = self.instance
            if not an_active_admin_remains(updated.pk, updated.is_active, updated.is_admin_unit):
                self.add_error(None, NO_ADMIN_LEFT_MESSAGE)
                return False
            self.save()
        return True
