from django import forms
from django.contrib.auth.forms import BaseUserCreationForm

from .models import Unit


class UnitCreateForm(BaseUserCreationForm):
    class Meta:
        model = Unit
        fields = ("username", "display_name", "kind")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["display_name"].required = True
        self.fields["password1"].label = "Şifre"
        self.fields["password2"].label = "Şifre (tekrar)"


class UnitUpdateForm(forms.ModelForm):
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
