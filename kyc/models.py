from django.conf import settings
from django.db import models


class KycRecord(models.Model):
    """History of verification attempts. The full BVN/NIN is NEVER stored, only the last 4 digits."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="kyc_records")
    provider = models.CharField(max_length=30)
    id_type = models.CharField(max_length=3)  # bvn | nin
    id_last4 = models.CharField(max_length=4)
    provider_reference = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=30)
    detail = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
