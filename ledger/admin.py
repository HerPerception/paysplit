from django.contrib import admin

from .models import Account, Line, Movement


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Account)
class AccountAdmin(ReadOnlyAdmin):
    list_display = ("id", "kind", "owner", "name", "currency")


@admin.register(Movement)
class MovementAdmin(ReadOnlyAdmin):
    list_display = ("reference", "type", "created_at")
    search_fields = ("reference",)


@admin.register(Line)
class LineAdmin(ReadOnlyAdmin):
    list_display = ("movement", "account", "amount_kobo")
