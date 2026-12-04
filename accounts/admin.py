from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import UserChangeForm

from .forms import NO_ADMIN_LEFT_MESSAGE, DeactivationGuardMixin, an_active_admin_remains
from .models import Unit

SELF_LOCKED_FIELDS = ("is_active", "is_superuser", "kind")


class UnitAdminChangeForm(DeactivationGuardMixin, UserChangeForm):
    def clean(self):
        cleaned = super().clean()
        if self.instance.pk:
            blocker = self.locked_deactivation_blocker(Unit.objects.select_for_update().get(pk=self.instance.pk))
            if blocker:
                raise forms.ValidationError(blocker)
            kind = cleaned.get("kind", self.instance.kind)
            is_superuser = cleaned.get("is_superuser", self.instance.is_superuser)
            is_active = cleaned.get("is_active", self.instance.is_active)
            is_admin = kind == Unit.Kind.ADMIN or is_superuser
            if not an_active_admin_remains(self.instance.pk, is_active, is_admin):
                raise forms.ValidationError(NO_ADMIN_LEFT_MESSAGE)
        return cleaned


@admin.register(Unit)
class UnitAdmin(UserAdmin):
    form = UnitAdminChangeForm
    list_display = ("username", "display_name", "kind", "is_active", "is_staff")
    list_filter = ("kind", "is_active", "is_staff", "is_superuser")
    search_fields = ("username", "display_name")
    fieldsets = UserAdmin.fieldsets + (("Birim bilgileri", {"fields": ("display_name", "kind")}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("Birim bilgileri", {"fields": ("display_name", "kind")}),)

    def has_delete_permission(self, request, obj=None):
        return False

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions

    def get_readonly_fields(self, request, obj=None):
        readonly = super().get_readonly_fields(request, obj)
        if obj is not None and obj.pk == request.user.pk:
            return (*readonly, *SELF_LOCKED_FIELDS)
        return readonly
