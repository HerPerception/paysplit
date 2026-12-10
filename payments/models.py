from django.conf import settings
from django.db import models
from django.db.models import Q


class CollectionAccount(models.Model):
    """The user's dedicated virtual account where salary is paid."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="collection_account")
    provider = models.CharField(max_length=30)
    account_number = models.CharField(max_length=20, unique=True)
    account_name = models.CharField(max_length=160)
    bank_name = models.CharField(max_length=120)
    provider_customer_code = models.CharField(max_length=100, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)


class WebhookEvent(models.Model):
    """One row per provider event ever received. Unique key = duplicate protection."""

    provider = models.CharField(max_length=30)
    event_id = models.CharField(max_length=200)
    event_type = models.CharField(max_length=60)
    payload = models.JSONField(default=dict)
    processed = models.BooleanField(default=False)
    note = models.CharField(max_length=200, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["provider", "event_id"], name="uniq_provider_event")]


class SalaryPayment(models.Model):
    class Source(models.TextChoices):
        LIVE = "live"
        ADMIN_TEST = "admin_test"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="salary_payments")
    webhook_event = models.OneToOneField(WebhookEvent, null=True, on_delete=models.PROTECT, related_name="salary_payment")
    provider = models.CharField(max_length=30)
    provider_reference = models.CharField(max_length=200, blank=True)
    amount_kobo = models.BigIntegerField()
    currency = models.CharField(max_length=3, default="NGN")
    source = models.CharField(max_length=12, choices=Source.choices, default=Source.LIVE)
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [models.CheckConstraint(condition=Q(amount_kobo__gt=0), name="salary_amount_positive")]


class Transfer(models.Model):
    """An external payment to a Beneficiary. Status lives here; ledger rows never change."""

    class Status(models.TextChoices):
        PENDING = "pending"        # created, not sent yet
        PROCESSING = "processing"  # sent, waiting for the provider's final answer
        UNKNOWN = "unknown"        # sent but the answer was lost: money stays in transit until reconciled
        RETRYING = "retrying"      # provider confirmed it never saw it: will be sent again, same reference
        SUCCESS = "success"
        FAILED = "failed"
        REVERSED = "reversed"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="transfers")
    beneficiary = models.ForeignKey("splits.Beneficiary", on_delete=models.PROTECT, related_name="transfers")
    item = models.OneToOneField("splits.SplitExecutionItem", on_delete=models.PROTECT, related_name="transfer")
    amount_kobo = models.BigIntegerField()
    currency = models.CharField(max_length=3, default="NGN")
    reference = models.CharField(max_length=60, unique=True)  # our idempotency key, reused on every retry
    provider_reference = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=255, blank=True)
    needs_review = models.BooleanField(default=False)  # provider and ledger disagree: a human must look
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    finalized_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    FINAL = ("success", "failed", "reversed")

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [models.CheckConstraint(condition=Q(amount_kobo__gt=0), name="transfer_amount_positive")]

    @property
    def user_message(self) -> str:
        """Plain-language explanation for the account holder. Never shows the provider's raw message."""
        if self.status == self.Status.SUCCESS:
            return ""
        if self.needs_review:
            return "We are reviewing this transfer and will update you. Your funds are safe."
        if self.status in (self.Status.FAILED, self.Status.REVERSED):
            if "gave up" in (self.last_error or ""):
                return ("We could not reach the payment provider after several attempts. "
                        "Your money was returned to your salary account.")
            return "The payment provider declined this transfer. Your money was returned to your salary account."
        return "This transfer is still being confirmed. We will update you when it completes."

    @property
    def public_status(self):
        """The four-status vocabulary clients see. An uncertain result is never shown as failed."""
        return {
            "pending": "pending", "processing": "pending", "unknown": "pending", "retrying": "retrying",
            "success": "success", "failed": "failed", "reversed": "failed",
        }[self.status]


class TransferAttempt(models.Model):
    transfer = models.ForeignKey(Transfer, on_delete=models.CASCADE, related_name="attempt_log")
    number = models.PositiveSmallIntegerField()
    outcome = models.CharField(max_length=30)
    detail = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
