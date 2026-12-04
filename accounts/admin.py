from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import UserChangeForm

from .forms import DeactivationGuardMixin
from .models import Unit


class UnitAdminChangeForm(DeactivationGuardMixin, UserChangeForm):
    pass


@admin.register(Unit)
class UnitAdmin(UserAdmin):
    form = UnitAdminChangeForm
    list_display = ("username", "display_name", "kind", "is_active", "is_staff")
    list_filter = ("kind", "is_active", "is_staff", "is_superuser")
    search_fields = ("username", "display_name")
    fieldsets = UserAdmin.fieldsets + (("Birim bilgileri", {"fields": ("display_name", "kind")}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("Birim bilgileri", {"fields": ("display_name", "kind")}),)
