import calendar
import datetime

from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from common.audit import audit
from common.exceptions import Conflict
from common.permissions import EmailVerified, KycApproved, OwnedQuerysetMixin
from ledger import services as ledger
from ledger.models import Movement
from payments.models import CollectionAccount, SalaryPayment, Transfer
from payments.providers import get_payment_provider
from payments.providers.base import ProviderError, ProviderRejected

from . import services
from .models import Beneficiary, SplitExecution, SplitRule, Wallet
from .serializers import (
    BeneficiarySerializer, ExecutionSerializer, RuleSerializer, SimulateSerializer, WalletSerializer,
)


class WalletViewSet(OwnedQuerysetMixin, viewsets.ModelViewSet):
    serializer_class = WalletSerializer
    queryset = Wallet.objects.filter(is_deleted=False)

    def perform_create(self, serializer):
        user = self.request.user
        account = ledger.create_wallet_account(user, serializer.validated_data["name"])
        wallet = serializer.save(user=user, account=account)
        audit(user, "wallet.create", target_type="wallet", target_id=wallet.pk, request=self.request)

    def perform_update(self, serializer):
        wallet = serializer.save()
        audit(self.request.user, "wallet.update", target_type="wallet", target_id=wallet.pk, request=self.request)

    def perform_destroy(self, wallet):
        if ledger.balance(wallet.account) != 0:
            raise Conflict("A wallet with money in it cannot be deleted. Move or spend the balance first.")
        if wallet.rules.exclude(status=SplitRule.Status.DELETED).exists():
            raise Conflict("Delete or reassign this wallet's split rule first.")
        wallet.is_deleted = True
        wallet.save(update_fields=["is_deleted"])
        audit(self.request.user, "wallet.delete", target_type="wallet", target_id=wallet.pk, request=self.request)


class BeneficiaryViewSet(OwnedQuerysetMixin, viewsets.ModelViewSet):
    serializer_class = BeneficiarySerializer
    queryset = Beneficiary.objects.filter(is_deleted=False)

    def _resolve(self, serializer, data):
        provider = get_payment_provider()
        try:
            name = provider.resolve_account(data["account_number"], data["bank_code"])
        except ProviderRejected:
            raise ValidationError({"account_number": "We could not verify this account. Check the bank and account number."})
        except ProviderError:
            raise ValidationError({"detail": "Account lookup is temporarily unavailable. Try again shortly."})
        bank = next((b["name"] for b in _safe_banks(provider) if b["code"] == data["bank_code"]), "")
        return name, bank

    def perform_create(self, serializer):
        name, bank = self._resolve(serializer, serializer.validated_data)
        b = serializer.save(user=self.request.user, account_name=name, bank_name=bank)
        audit(self.request.user, "beneficiary.create", target_type="beneficiary", target_id=b.pk, request=self.request)

    def perform_update(self, serializer):
        data = serializer.validated_data
        extra = {}
        changed = ("account_number" in data and data["account_number"] != serializer.instance.account_number) or (
            "bank_code" in data and data["bank_code"] != serializer.instance.bank_code
        )
        if changed:  # critical change: re-verify the account and forget the old provider recipient
            merged = {
                "account_number": data.get("account_number", serializer.instance.account_number),
                "bank_code": data.get("bank_code", serializer.instance.bank_code),
            }
            name, bank = self._resolve(serializer, merged)
            extra = {"account_name": name, "bank_name": bank, "recipient_code": ""}
        b = serializer.save(**extra)
        audit(self.request.user, "beneficiary.update", target_type="beneficiary", target_id=b.pk, request=self.request)

    def perform_destroy(self, b):
        if b.rules.exclude(status=SplitRule.Status.DELETED).exists():
            raise Conflict("Delete this beneficiary's split rule first.")
        if b.transfers.filter(status__in=["pending", "processing", "unknown", "retrying"]).exists():
            raise Conflict("This beneficiary has transfers in progress.")
        b.is_deleted = True
        b.save(update_fields=["is_deleted"])
        audit(self.request.user, "beneficiary.delete", target_type="beneficiary", target_id=b.pk, request=self.request)


def _safe_banks(provider):
    try:
        return provider.list_banks()
    except ProviderError:
        return []


class BanksView(APIView):
    @extend_schema(responses={200: inline_serializer("Bank", {"code": serializers.CharField(), "name": serializers.CharField()}, many=True)})
    def get(self, request):
        return Response(_safe_banks(get_payment_provider()))


class RuleViewSet(OwnedQuerysetMixin, viewsets.ModelViewSet):
    serializer_class = RuleSerializer
    queryset = SplitRule.objects.exclude(status=SplitRule.Status.DELETED).select_related("wallet", "beneficiary")
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        qs = super().get_queryset()
        wanted = self.request.query_params.get("status")
        return qs.filter(status=wanted) if wanted else qs

    def perform_create(self, serializer):
        rule = serializer.save(user=self.request.user)
        audit(self.request.user, "rule.create", target_type="rule", target_id=rule.pk, request=self.request)

    def perform_update(self, serializer):
        rule = serializer.save()
        audit(self.request.user, "rule.update", target_type="rule", target_id=rule.pk,
              metadata={"status": rule.status}, request=self.request)

    def perform_destroy(self, rule):
        rule.status = SplitRule.Status.DELETED  # history keeps pointing at it
        rule.save(update_fields=["status"])
        audit(self.request.user, "rule.delete", target_type="rule", target_id=rule.pk, request=self.request)


class ExecutionViewSet(OwnedQuerysetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = ExecutionSerializer
    queryset = SplitExecution.objects.prefetch_related("items__transfer")


class SimulateView(APIView):
    """What would my rules do with this salary? No money moves."""

    @extend_schema(request=SimulateSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        ser = SimulateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(services.preview_split(request.user, ser.validated_data["salary_kobo"]))


class RunNowPreviewView(APIView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        payments = SalaryPayment.objects.filter(user=request.user, execution__isnull=True).order_by("created_at")
        return Response({
            "eligible": services.is_eligible(request.user),
            "unallocated_payments": [
                {"salary_payment_id": p.pk, "received_at": p.created_at, **services.preview_split(request.user, p.amount_kobo)}
                for p in payments
            ],
        })


class RunNowView(APIView):
    throttle_scope = "sensitive"

    def get_permissions(self):
        return [IsAuthenticated(), EmailVerified(), KycApproved()]

    @extend_schema(request=None, responses={200: ExecutionSerializer(many=True)})
    def post(self, request):
        """Splits salary that has arrived but not been split yet. Never splits the same money twice."""
        executions = services.run_pending_splits_for_user(request.user, trigger="manual")
        if not executions:
            raise Conflict("There is no unallocated salary to split.")
        from payments.recovery import send_due_transfers

        for e in executions:
            audit(request.user, "split.run_now", target_type="execution", target_id=e.pk, request=request)
        send_due_transfers()
        fresh = SplitExecution.objects.filter(pk__in=[e.pk for e in executions]).prefetch_related("items__transfer")
        return Response(ExecutionSerializer(fresh, many=True).data)


def next_expected_date(day, today=None):
    if not day:
        return None
    today = today or timezone.localdate()
    year, month = today.year, today.month
    for _ in range(2):
        d = datetime.date(year, month, min(day, calendar.monthrange(year, month)[1]))
        if d >= today:
            return d
        month, year = (1, year + 1) if month == 12 else (month + 1, year)
    return d


class DashboardView(APIView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        user = request.user
        accounts = ledger.get_user_accounts(user)
        salary_balance = ledger.balance(accounts["salary"])
        wallets = list(Wallet.objects.filter(user=user, is_deleted=False))
        wallet_rows = [{"id": w.pk, "name": w.name, "category": w.category, "balance_kobo": ledger.balance(w.account)} for w in wallets]
        month_start = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        payments = SalaryPayment.objects.filter(user=user)
        received_total = payments.aggregate(t=Coalesce(Sum("amount_kobo"), 0))["t"]
        received_month = payments.filter(created_at__gte=month_start).aggregate(t=Coalesce(Sum("amount_kobo"), 0))["t"]
        test_included = payments.filter(source="admin_test").aggregate(t=Coalesce(Sum("amount_kobo"), 0))["t"]
        allocated = SplitExecution.objects.filter(user=user).aggregate(t=Coalesce(Sum("allocated_kobo"), 0))["t"]
        expected = next_expected_date(user.expected_salary_day)
        recent_moves = Movement.objects.filter(lines__account__owner=user).distinct()[:5]
        return Response({
            "kyc_status": user.kyc_status,
            "prompts": _prompts(user),
            "salary_account": _account_summary(user, salary_balance),
            "salary_received_total_kobo": received_total,
            "salary_received_this_month_kobo": received_month,
            "of_which_admin_test_payins_kobo": test_included,  # labelled, never passed off as live salary
            "total_allocated_kobo": allocated,
            "total_wallet_balance_kobo": sum(w["balance_kobo"] for w in wallet_rows),
            "salary_remaining_kobo": salary_balance,
            "next_expected_salary_date": expected,  # an estimate, never a confirmation
            "next_expected_split_date": expected,
            "wallets": wallet_rows,
            "recent_executions": ExecutionSerializer(
                SplitExecution.objects.filter(user=user).prefetch_related("items__transfer")[:3], many=True
            ).data,
            "recent_transaction_references": [m.reference for m in recent_moves],
            "unallocated_salary_payments": SalaryPayment.objects.filter(user=user, execution__isnull=True).count(),
        })


def _account_summary(user, balance_kobo):
    acct = CollectionAccount.objects.filter(user=user).first()
    if not acct:
        return None
    return {"account_number": acct.account_number, "account_name": acct.account_name,
            "bank_name": acct.bank_name, "balance_kobo": balance_kobo, "simulated": acct.provider == "simulated"}


def _prompts(user):
    prompts = []
    if not user.country or not user.phone:
        prompts.append("complete_profile")
    if user.kyc_status != "approved":
        prompts.append("complete_identity_verification")
    elif not CollectionAccount.objects.filter(user=user).exists():
        prompts.append("provision_salary_account")
    if not user.expected_salary_day:
        prompts.append("set_expected_salary_date")
    return prompts
