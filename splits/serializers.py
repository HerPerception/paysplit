from django.db.models import Sum
from django.db.models.functions import Coalesce
from rest_framework import serializers

from ledger import services as ledger
from ledger.models import Line, Movement
from users.models import KycStatus

from .models import Beneficiary, SplitExecution, SplitExecutionItem, SplitRule, Wallet


def mask_account(number: str) -> str:
    return "*" * max(len(number) - 4, 0) + number[-4:]


# ----------------------------------------------------------------- wallets
class WalletSerializer(serializers.ModelSerializer):
    balance_kobo = serializers.SerializerMethodField()
    total_allocated_kobo = serializers.SerializerMethodField()
    target_progress_percent = serializers.SerializerMethodField()
    rule_id = serializers.SerializerMethodField()
    currency = serializers.CharField(read_only=True, default="NGN")

    class Meta:
        model = Wallet
        fields = [
            "id", "name", "category", "target_kobo", "description", "currency", "balance_kobo",
            "total_allocated_kobo", "target_progress_percent", "rule_id", "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    def get_balance_kobo(self, obj) -> int:
        return ledger.balance(obj.account)

    def get_total_allocated_kobo(self, obj) -> int:
        return Line.objects.filter(
            account=obj.account, movement__type=Movement.Type.ALLOCATE
        ).aggregate(t=Coalesce(Sum("amount_kobo"), 0))["t"]

    def get_target_progress_percent(self, obj) -> "int | None":
        if not obj.target_kobo:
            return None
        return min(100, ledger.balance(obj.account) * 100 // obj.target_kobo)

    def get_rule_id(self, obj) -> "int | None":
        rule = obj.rules.exclude(status=SplitRule.Status.DELETED).first()
        return rule.pk if rule else None

    def validate_target_kobo(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("Target must be a positive amount in kobo.")
        return value


# ----------------------------------------------------------------- beneficiaries
class BeneficiarySerializer(serializers.ModelSerializer):
    account_number = serializers.CharField(write_only=True, min_length=10, max_length=10)
    account_number_masked = serializers.SerializerMethodField()
    rule_id = serializers.SerializerMethodField()

    class Meta:
        model = Beneficiary
        fields = [
            "id", "name", "category", "bank_code", "bank_name", "account_number", "account_number_masked",
            "account_name", "narration", "rule_id", "created_at",
        ]
        read_only_fields = ["id", "account_name", "created_at"]

    def get_account_number_masked(self, obj) -> str:
        return mask_account(obj.account_number)

    def get_rule_id(self, obj) -> "int | None":
        rule = obj.rules.exclude(status=SplitRule.Status.DELETED).first()
        return rule.pk if rule else None

    def validate_account_number(self, value):
        if not value.isdigit():
            raise serializers.ValidationError("Account number must be 10 digits.")
        return value


# ----------------------------------------------------------------- rules
class RuleSerializer(serializers.ModelSerializer):
    destination_type = serializers.ChoiceField(choices=["wallet", "beneficiary"], write_only=True)
    destination_id = serializers.IntegerField(write_only=True)
    amount_kobo = serializers.IntegerField(source="fixed_amount_kobo", required=False, allow_null=True, min_value=1)
    percent_bps = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=10000,
                                           help_text="Basis points. 1000 = 10%.")

    class Meta:
        model = SplitRule
        fields = [
            "id", "name", "destination_type", "destination_id", "method", "amount_kobo", "percent_bps",
            "priority", "status", "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    def to_representation(self, obj):
        data = super().to_representation(obj)
        data["destination_type"] = obj.destination_type
        data["destination_id"] = obj.wallet_id or obj.beneficiary_id
        return data

    def validate_priority(self, value):
        if not 1 <= value <= 10:
            raise serializers.ValidationError("Priority must be between 1 (first) and 10 (last).")
        return value

    def validate_status(self, value):
        if value == SplitRule.Status.DELETED:
            raise serializers.ValidationError("Use DELETE to remove a rule.")
        return value

    def validate(self, attrs):
        request = self.context["request"]
        user = request.user
        instance = self.instance
        method = attrs.get("method", instance.method if instance else None)
        fixed = attrs.get("fixed_amount_kobo", instance.fixed_amount_kobo if instance else None)
        bps = attrs.get("percent_bps", instance.percent_bps if instance else None)
        if method == SplitRule.Method.FIXED:
            if not fixed:
                raise serializers.ValidationError({"amount_kobo": "Required for a fixed rule."})
            attrs["fixed_amount_kobo"], attrs["percent_bps"] = fixed, None
        elif method == SplitRule.Method.PERCENT:
            if not bps:
                raise serializers.ValidationError({"percent_bps": "Required for a percentage rule."})
            attrs["percent_bps"], attrs["fixed_amount_kobo"] = bps, None
        else:
            raise serializers.ValidationError({"method": "Use 'fixed' or 'percent'."})

        if instance is None:  # destination is chosen once; reconfigure the rule, don't move it
            dtype, did = attrs.pop("destination_type"), attrs.pop("destination_id")
            if dtype == "wallet":
                dest = Wallet.objects.filter(pk=did, user=user, is_deleted=False).first()
                key = "wallet"
            else:
                dest = Beneficiary.objects.filter(pk=did, user=user, is_deleted=False).first()
                key = "beneficiary"
            if dest is None:
                raise serializers.ValidationError({"destination_id": "Destination not found."})
            existing = dest.rules.exclude(status=SplitRule.Status.DELETED).first()
            if existing:
                raise serializers.ValidationError(
                    {"destination_id": f"This destination already has a rule (id {existing.pk}). Update that rule instead."}
                )
            attrs[key] = dest
        else:
            attrs.pop("destination_type", None)
            attrs.pop("destination_id", None)

        new_status = attrs.get("status", instance.status if instance else SplitRule.Status.DRAFT)
        if new_status == SplitRule.Status.ACTIVE:
            if user.kyc_status != KycStatus.APPROVED:
                raise serializers.ValidationError({"status": "Identity verification must be approved before a rule can be activated."})
            others = SplitRule.objects.filter(user=user, status=SplitRule.Status.ACTIVE, method=SplitRule.Method.PERCENT)
            if instance:
                others = others.exclude(pk=instance.pk)
            total = others.aggregate(t=Coalesce(Sum("percent_bps"), 0))["t"]
            if method == SplitRule.Method.PERCENT and total + attrs["percent_bps"] > 10000:
                raise serializers.ValidationError({"percent_bps": "Active percentage rules cannot add up to more than 100%."})
        return attrs


# ----------------------------------------------------------------- executions
class ExecutionItemSerializer(serializers.ModelSerializer):
    transfer_status = serializers.SerializerMethodField()
    transfer_message = serializers.SerializerMethodField()

    class Meta:
        model = SplitExecutionItem
        fields = [
            "id", "rule_id", "rule_name", "destination_type", "destination_name", "priority",
            "requested_kobo", "available_kobo", "allocated_kobo", "status", "reason", "transfer_status",
            "transfer_message",
        ]

    def get_transfer_message(self, obj) -> "str | None":
        t = getattr(obj, "transfer", None)
        return t.user_message if t else None

    def get_transfer_status(self, obj) -> "str | None":
        t = getattr(obj, "transfer", None)
        return t.public_status if t else None


class ExecutionSerializer(serializers.ModelSerializer):
    items = ExecutionItemSerializer(many=True, read_only=True)
    salary_payment_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = SplitExecution
        fields = [
            "id", "reference", "trigger", "status", "salary_payment_id", "salary_amount_kobo",
            "allocated_kobo", "remaining_kobo", "created_at", "completed_at", "items",
        ]


class SimulateSerializer(serializers.Serializer):
    salary_kobo = serializers.IntegerField(min_value=1)
