from django.contrib import admin

from .models import User


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ("email", "first_name", "last_name", "kyc_status", "email_verified", "is_staff")
    search_fields = ("email", "first_name", "last_name")
    exclude = ("password",)
