from django import forms
from django.contrib.auth.forms import BaseUserCreationForm
from django.db import transaction
from django.db.models import Q

from .models import Unit, deactivation_blocker


class DeactivationGuardMixin:
    def clean_is_active(self):
        is_active = self.cleaned_data["is_active"]
        if self.instance.pk and self.instance.is_active and not is_active:
            blocker = deactivation_blocker(self.instance)
            if blocker:
                raise forms.ValidationError(blocker)
        return is_active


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
            active_admin_ids = set(
                Unit.objects.select_for_update()
                .filter(Q(kind=Unit.Kind.ADMIN) | Q(is_superuser=True), is_active=True)
                .values_list("pk", flat=True)
            )
            updated = self.instance
            remains = bool(active_admin_ids - {updated.pk}) or (
                updated.is_active and updated.is_admin_unit
            )
            if not remains:
                self.add_error(None, "Bu değişiklikten sonra sistemde aktif yönetici kalmayacağı için kaydedilemedi.")
                return False
            self.save()
        return True
