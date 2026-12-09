from django.conf import settings
from django.db import models

from common.models import ImmutableModel


class Account(models.Model):
    class Kind(models.TextChoices):
        SALARY = "salary", "Salary account"
        WALLET = "wallet", "Wallet"
        IN_TRANSIT = "in_transit", "In transit"
        EXTERNAL = "external", "External / provider"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="ledger_accounts"
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    name = models.CharField(max_length=120, blank=True)
    currency = models.CharField(max_length=3, default="NGN")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "kind"],
                condition=models.Q(kind__in=["salary", "in_transit"]),
                name="one_salary_and_one_in_transit_per_user",
            ),
            models.UniqueConstraint(
                fields=["kind"], condition=models.Q(kind="external"), name="single_external_account"
            ),
        ]

    def __str__(self):
        return f"{self.kind}:{self.owner_id}:{self.name}"


class Movement(ImmutableModel):
    """One business event. Its lines sum to zero. Never edited, never deleted."""

    class Type(models.TextChoices):
        CREDIT = "credit", "Salary received"
        ALLOCATE = "allocate", "Wallet allocation"
        RESERVE = "reserve", "Transfer reserved"
        SETTLE = "settle", "Transfer completed"
        RELEASE = "release", "Transfer failed, funds returned"
        REVERSAL = "reversal", "Transfer reversed"

    reference = models.CharField(max_length=200, unique=True)
    type = models.CharField(max_length=20, choices=Type.choices)
    description = models.CharField(max_length=255, blank=True)
    currency = models.CharField(max_length=3, default="NGN")
    salary_payment = models.ForeignKey(
        "payments.SalaryPayment", null=True, blank=True, on_delete=models.PROTECT, related_name="movements"
    )
    execution = models.ForeignKey(
        "splits.SplitExecution", null=True, blank=True, on_delete=models.PROTECT, related_name="movements"
    )
    rule = models.ForeignKey(
        "splits.SplitRule", null=True, blank=True, on_delete=models.PROTECT, related_name="movements"
    )
    transfer = models.ForeignKey(
        "payments.Transfer", null=True, blank=True, on_delete=models.PROTECT, related_name="movements"
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class Line(ImmutableModel):
    """Signed amount in kobo. Positive raises the account's balance, negative lowers it."""

    movement = models.ForeignKey(Movement, on_delete=models.PROTECT, related_name="lines")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="lines")
    amount_kobo = models.BigIntegerField()

    class Meta:
        constraints = [models.CheckConstraint(condition=~models.Q(amount_kobo=0), name="line_amount_not_zero")]
