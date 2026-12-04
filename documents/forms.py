from django import forms
from django.conf import settings

from flows.models import Flow

from . import services
from .models import REFERENCE_MAX_LENGTH, reference_validator

NOTE_ATTRS = {"rows": 2, "maxlength": services.NOTE_MAX_LENGTH}


class UploadField(forms.FileField):
    def validate(self, value):
        super().validate(value)
        if value is not None:
            try:
                services.validate_upload(value)
            except services.DocumentError as error:
                raise forms.ValidationError(str(error)) from error


def note_field(required=False, label="Not"):
    return forms.CharField(
        label=label,
        required=required,
        max_length=services.NOTE_MAX_LENGTH,
        widget=forms.Textarea(attrs=NOTE_ATTRS),
    )


class DocumentCreateForm(forms.Form):
    flow = forms.ModelChoiceField(label="Akış", queryset=Flow.objects.none(), empty_label="Akış seçin")
    reference = forms.CharField(
        label="Evrak / öğrenci numarası",
        max_length=REFERENCE_MAX_LENGTH,
        validators=[reference_validator],
        help_text="Dosya adında kullanılır. Harf, rakam, “-”, “_” ve “.” kullanabilirsiniz.",
    )
    title = forms.CharField(label="Açıklama", required=False, max_length=200)
    file = UploadField(label="Dosya")

    def __init__(self, *args, unit, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["flow"].queryset = Flow.objects.filter(start_unit=unit, is_active=True)
        self.fields["file"].help_text = f"En fazla {settings.MAX_UPLOAD_MB} MB."


class RevisionForm(forms.Form):
    file = UploadField(label="Yeni dosya")
    note = note_field()


class SignForm(forms.Form):
    password = forms.CharField(
        label="Şifreniz",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
    file = UploadField(
        label="İmzalı dosya (isteğe bağlı)",
        required=False,
        help_text="Yüklemezseniz son versiyonun kopyası imzalı versiyon olarak kaydedilir.",
    )
    note = note_field()


class ForwardForm(forms.Form):
    target = forms.ModelChoiceField(
        label="Gönderilecek birim",
        queryset=None,
        widget=forms.RadioSelect,
        empty_label=None,
    )
    note = note_field()

    def __init__(self, *args, document, unit, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["target"].queryset = services.forward_targets(document, unit)
        self.fields["target"].label_from_instance = lambda target: f"{target} ({target.username})"


class ReturnForm(forms.Form):
    note = note_field(required=True, label="İade nedeni")


class ReassignForm(forms.Form):
    target = forms.ModelChoiceField(
        label="Aktarılacak birim", queryset=None, empty_label="Birim seçin"
    )
    note = note_field(required=True, label="Aktarma nedeni")

    def __init__(self, *args, document, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["target"].queryset = services.reassign_targets(document)
        self.fields["target"].label_from_instance = lambda target: f"{target} ({target.username})"
