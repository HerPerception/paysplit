from rest_framework.permissions import BasePermission

from users.models import KycStatus


class EmailVerified(BasePermission):
    message = "Verify your email address before continuing."
    code = "email_not_verified"

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and (user.email_verified or user.is_staff))


class KycApproved(BasePermission):
    """One shared guard for every action that moves money or activates execution."""

    message = "Identity verification must be approved before you can do this."
    code = "kyc_not_approved"

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.kyc_status == KycStatus.APPROVED)


class OwnedQuerysetMixin:
    """Scope every query to the logged-in user in one place so no endpoint can forget."""

    owner_field = "user"

    def get_queryset(self):
        return super().get_queryset().filter(**{self.owner_field: self.request.user})
