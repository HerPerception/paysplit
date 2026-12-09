import itertools
import time

from django.db.models import Count, Q, Sum
from django.db.models.functions import Coalesce
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import generics, serializers
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from common.audit import audit
from common.models import AuditLog
from ledger import services as ledger
from ledger.models import Account
from payments import services as pay_services
from payments.models import CollectionAccount, SalaryPayment, Transfer
from payments.providers import get_payment_provider
from payments.views import attempt_split
from splits.models import Beneficiary, SplitExecution, SplitRule, Wallet
from splits.serializers import BeneficiarySerializer, ExecutionSerializer, RuleSerializer, WalletSerializer
from users.models import KycStatus, User


class AdminBase:
    permission_classes = [IsAdminUser]  # staff only; customers get 403


class AdminUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name", "country", "kyc_status", "email_verified", "date_joined"]


class StatsView(AdminBase, APIView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        customers = User.objects.filter(is_staff=False)
        verified = customers.filter(kyc_status=KycStatus.APPROVED).count()
        live = SalaryPayment.objects.filter(source="live").aggregate(t=Coalesce(Sum("amount_kobo"), 0))["t"]
        test = SalaryPayment.objects.filter(source="admin_test").aggregate(t=Coalesce(Sum("amount_kobo"), 0))["t"]
        return Response({
            "total_users": customers.count(), "verified_users": verified,
            "unverified_users": customers.count() - verified,
            "total_salary_confirmed_kobo": live, "total_test_payins_kobo": test,
        })


class UserListView(AdminBase, generics.ListAPIView):
    serializer_class = AdminUserSerializer

    def get_queryset(self):
        qs = User.objects.filter(is_staff=False).order_by("-date_joined")
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(Q(email__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
        status = self.request.query_params.get("kyc_status")
        return qs.filter(kyc_status=status) if status else qs

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        accounts = set(CollectionAccount.objects.values_list("user_id", flat=True))
        for row in response.data["results"]:
            row["pay_in_eligible"] = row["kyc_status"] == KycStatus.APPROVED and row["id"] in accounts
            if not row["pay_in_eligible"]:
                row["pay_in_blocked_reason"] = (
                    "KYC not approved" if row["kyc_status"] != KycStatus.APPROVED else "No salary account provisioned"
                )
        return response


class SalaryPaymentSerializer(serializers.ModelSerializer):
    user_email = serializers.EmailField(source="user.email", read_only=True)
    execution_status = serializers.SerializerMethodField()

    class Meta:
        model = SalaryPayment
        fields = ["id", "user_id", "user_email", "amount_kobo", "currency", "source", "provider",
                  "provider_reference", "initiated_by_id", "execution_status", "created_at"]

    def get_execution_status(self, obj) -> str:
        e = getattr(obj, "execution", None)
        return e.status if e else "not_split_yet"


class UserDetailView(AdminBase, APIView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request, user_id):
        user = generics.get_object_or_404(User.objects.filter(is_staff=False), pk=user_id)
        acct = CollectionAccount.objects.filter(user=user).first()
        rules = SplitRule.objects.filter(user=user).exclude(status="deleted")
        return Response({
            "user": AdminUserSerializer(user).data,
            "salary_account": {"account_number": acct.account_number, "bank_name": acct.bank_name} if acct else None,
            "salary_balance_kobo": ledger.balance(ledger.get_user_accounts(user)["salary"]),
            "salary_payments": SalaryPaymentSerializer(SalaryPayment.objects.filter(user=user)[:20], many=True).data,
            "wallets": WalletSerializer(Wallet.objects.filter(user=user, is_deleted=False), many=True).data,
            "beneficiaries": BeneficiarySerializer(Beneficiary.objects.filter(user=user, is_deleted=False), many=True).data,
            "rules": RuleSerializer(rules, many=True, context={"request": request}).data,
            "executions": ExecutionSerializer(
                SplitExecution.objects.filter(user=user).prefetch_related("items__transfer")[:20], many=True
            ).data,
        })


class SalaryPaymentListView(AdminBase, generics.ListAPIView):
    serializer_class = SalaryPaymentSerializer

    def get_queryset(self):
        qs = SalaryPayment.objects.select_related("user", "execution")
        p = self.request.query_params
        if p.get("user_id"):
            qs = qs.filter(user_id=p["user_id"])
        if p.get("source"):
            qs = qs.filter(source=p["source"])
        return qs


class PayInSerializer(serializers.Serializer):
    user_id = serializers.IntegerField()
    amount_kobo = serializers.IntegerField(min_value=100)


_event_counter = itertools.count(int(time.time()))


class PayInView(AdminBase, APIView):
    """Admin test pay-in. Builds a signed provider-style event and runs it through the REAL webhook path,
    so signature check, dedup, ledger credit and split all execute exactly as for a live salary."""

    @extend_schema(request=PayInSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        ser = PayInSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user = generics.get_object_or_404(User.objects.filter(is_staff=False), pk=ser.validated_data["user_id"])
        acct = CollectionAccount.objects.filter(user=user).first()
        if user.kyc_status != KycStatus.APPROVED or acct is None:
            raise ValidationError({"detail": "Only verified users with a provisioned salary account can receive a test pay-in."})
        provider = get_payment_provider()
        raw, signature = provider.build_test_payin(
            account_number=acct.account_number, customer_code=acct.provider_customer_code,
            amount_kobo=ser.validated_data["amount_kobo"], event_id=str(next(_event_counter)),
        )
        result = pay_services.process_webhook(raw, signature)
        if result.outcome != "processed":
            raise ValidationError({"detail": f"Pay-in was not processed ({result.outcome})."})
        SalaryPayment.objects.filter(pk=result.payment_id).update(source="admin_test", initiated_by=request.user)
        audit(request.user, "admin.test_payin", target_type="user", target_id=user.pk,
              metadata={"amount_kobo": ser.validated_data["amount_kobo"], "payment_id": result.payment_id}, request=request)
        attempt_split(result.payment_id)
        payment = SalaryPayment.objects.select_related("user", "execution").get(pk=result.payment_id)
        execution = getattr(payment, "execution", None)
        return Response({
            "payment": SalaryPaymentSerializer(payment).data,
            "execution": ExecutionSerializer(execution).data if execution else None,
            "note": "Processed through the real webhook path. Provider environment decides whether this is sandbox money.",
        })


class AuditLogSerializer(serializers.ModelSerializer):
    actor_email = serializers.EmailField(source="actor.email", read_only=True, default=None)

    class Meta:
        model = AuditLog
        fields = ["id", "actor_id", "actor_email", "action", "target_type", "target_id", "metadata", "ip", "created_at"]


class AuditLogListView(AdminBase, generics.ListAPIView):
    serializer_class = AuditLogSerializer

    def get_queryset(self):
        qs = AuditLog.objects.select_related("actor")
        if self.request.query_params.get("action"):
            qs = qs.filter(action__startswith=self.request.query_params["action"])
        return qs


class ReconciliationView(AdminBase, APIView):
    """Read-only integrity report. Surfaces mismatches; never silently 'fixes' money."""

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        report = ledger.verify_ledger()
        in_flight = Transfer.objects.exclude(status__in=Transfer.FINAL)
        mismatches = []
        for user_id in set(in_flight.values_list("user_id", flat=True)) | set(
            Account.objects.filter(kind="in_transit").values_list("owner_id", flat=True)
        ):
            transit = Account.objects.filter(owner_id=user_id, kind="in_transit").first()
            expected = in_flight.filter(user_id=user_id).aggregate(t=Coalesce(Sum("amount_kobo"), 0))["t"]
            actual = ledger.balance(transit) if transit else 0
            if expected != actual:
                mismatches.append({"user_id": user_id, "in_transit_balance_kobo": actual, "unfinished_transfers_kobo": expected})
        return Response({
            "ledger": report,
            "in_transit_mismatches": mismatches,
            "transfers_needing_review": list(Transfer.objects.filter(needs_review=True).values_list("reference", flat=True)),
            "stuck_transfers": list(in_flight.filter(status__in=["unknown", "processing"]).values_list("reference", flat=True)),
            "salary_payments_not_split": list(SalaryPayment.objects.filter(execution__isnull=True).values_list("pk", flat=True)),
            "healthy": not (report["unbalanced_movements"] or report["grand_total_kobo"] or mismatches),
        })
