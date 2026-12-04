from django.contrib import admin

from .models import Document, DocumentVersion, Movement, Notification


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Document)
class DocumentAdmin(ReadOnlyAdmin):
    list_display = ("reference", "flow", "status", "current_unit", "created_by", "updated_at")
    list_filter = ("status", "flow")
    search_fields = ("reference", "title")
    date_hierarchy = "created_at"


@admin.register(DocumentVersion)
class DocumentVersionAdmin(ReadOnlyAdmin):
    list_display = ("document", "label", "action", "created_by", "size", "created_at")
    list_filter = ("action",)
    search_fields = ("document__reference", "original_filename")
    fields = (
        "document",
        "label",
        "action",
        "created_by",
        "original_filename",
        "stored_name",
        "size",
        "sha256",
        "note",
        "created_at",
    )
    readonly_fields = fields

    @admin.display(description="Sunucudaki ad")
    def stored_name(self, obj):
        return obj.file.name


@admin.register(Movement)
class MovementAdmin(ReadOnlyAdmin):
    list_display = ("document", "kind", "from_unit", "to_unit", "actor", "version", "created_at")
    list_filter = ("kind",)
    search_fields = ("document__reference",)


@admin.register(Notification)
class NotificationAdmin(ReadOnlyAdmin):
    list_display = ("recipient", "document", "message", "is_read", "created_at")
    list_filter = ("is_read",)
