from django.conf import settings
from django.db import models
from django.db.models import Q


class Wallet(models.Model):
    class Category(models.TextChoices):
        SAVINGS = "savings"
        EMERGENCY = "emergency"
        RENT = "rent"
        BILLS = "bills"
        EDUCATION = "education"
        TRAVEL = "travel"
        INVESTMENT = "investment"
        OTHER = "other"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="wallets")
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=20, choices=Category.choices)
    target_kobo = models.BigIntegerField(null=True, blank=True)  # informational only, never locks funds
    description = models.CharField(max_length=255, blank=True)
    account = models.OneToOneField("ledger.Account", on_delete=models.PROTECT, related_name="wallet")
    is_deleted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(target_kobo__isnull=True) | Q(target_kobo__gt=0), name="wallet_target_positive"
            )
        ]


class Beneficiary(models.Model):
    class Category(models.TextChoices):
        FAMILY = "family"
        PERSONAL = "personal"
        RENT = "rent"
        UTILITIES = "utilities"
        EDUCATION = "education"
        BILLS = "bills"
        OTHER = "other"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="beneficiaries")
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=20, choices=Category.choices)
    bank_code = models.CharField(max_length=20)
    bank_name = models.CharField(max_length=120, blank=True)
    account_number = models.CharField(max_length=20)
    account_name = models.CharField(max_length=160, blank=True)
    narration = models.CharField(max_length=120, blank=True)
    recipient_code = models.CharField(max_length=100, blank=True)  # provider's id for this recipient
    is_deleted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class SplitRule(models.Model):
    class Method(models.TextChoices):
        FIXED = "fixed"
        PERCENT = "percent"

    class Status(models.TextChoices):
        DRAFT = "draft"
        ACTIVE = "active"
        PAUSED = "paused"
        DELETED = "deleted"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="rules")
    name = models.CharField(max_length=120)
    wallet = models.ForeignKey(Wallet, null=True, blank=True, on_delete=models.PROTECT, related_name="rules")
    beneficiary = models.ForeignKey(
        Beneficiary, null=True, blank=True, on_delete=models.PROTECT, related_name="rules"
    )
    method = models.CharField(max_length=10, choices=Method.choices)
    fixed_amount_kobo = models.BigIntegerField(null=True, blank=True)
    percent_bps = models.PositiveIntegerField(null=True, blank=True, help_text="Basis points: 1000 = 10%")
    priority = models.PositiveSmallIntegerField(help_text="1 runs first, 10 runs last")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["priority", "created_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(method="fixed", fixed_amount_kobo__gt=0, percent_bps__isnull=True)
                    | Q(method="percent", percent_bps__gt=0, percent_bps__lte=10000, fixed_amount_kobo__isnull=True)
                ),
                name="rule_value_matches_method",
            ),
            models.CheckConstraint(condition=Q(priority__gte=1, priority__lte=10), name="rule_priority_1_to_10"),
            models.CheckConstraint(
                condition=(Q(wallet__isnull=False, beneficiary__isnull=True) | Q(wallet__isnull=True, beneficiary__isnull=False)),
                name="rule_has_exactly_one_destination",
            ),
            models.UniqueConstraint(
                fields=["wallet"], condition=Q(wallet__isnull=False) & ~Q(status="deleted"), name="one_live_rule_per_wallet"
            ),
            models.UniqueConstraint(
                fields=["beneficiary"],
                condition=Q(beneficiary__isnull=False) & ~Q(status="deleted"),
                name="one_live_rule_per_beneficiary",
            ),
        ]

    @property
    def destination(self):
        return self.wallet or self.beneficiary

    @property
    def destination_type(self):
        return "wallet" if self.wallet_id else "beneficiary"


class SplitExecution(models.Model):
    """The actual processing of a user's rules against one salary payment."""

    class Trigger(models.TextChoices):
        AUTO = "auto"
        MANUAL = "manual"

    class Status(models.TextChoices):
        SUCCESSFUL = "successful"
        PARTIALLY_COMPLETED = "partially_completed"
        FAILED = "failed"
        PENDING = "pending"

    reference = models.CharField(max_length=100, unique=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="executions")
    # One execution per salary payment, enforced by the database: this is the "never twice" guard.
    salary_payment = models.OneToOneField("payments.SalaryPayment", on_delete=models.PROTECT, related_name="execution")
    trigger = models.CharField(max_length=10, choices=Trigger.choices, default=Trigger.AUTO)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.PENDING)
    salary_amount_kobo = models.BigIntegerField()
    allocated_kobo = models.BigIntegerField(default=0)  # successful plus pending (committed) allocations
    remaining_kobo = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class SplitExecutionItem(models.Model):
    class Status(models.TextChoices):
        SUCCESS = "success"
        PENDING = "pending"
        FAILED = "failed"
        SKIPPED = "skipped"

    execution = models.ForeignKey(SplitExecution, on_delete=models.PROTECT, related_name="items")
    rule = models.ForeignKey(SplitRule, on_delete=models.PROTECT, related_name="items")
    # Snapshot so history survives later edits or deletes of the rule or destination.
    rule_name = models.CharField(max_length=120)
    destination_type = models.CharField(max_length=12)
    destination_name = models.CharField(max_length=160)
    priority = models.PositiveSmallIntegerField()
    requested_kobo = models.BigIntegerField()
    available_kobo = models.BigIntegerField(default=0)
    allocated_kobo = models.BigIntegerField(default=0)
    status = models.CharField(max_length=10, choices=Status.choices)
    reason = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ["priority", "id"]
        constraints = [models.UniqueConstraint(fields=["execution", "rule"], name="one_item_per_rule_per_execution")]
