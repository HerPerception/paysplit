import logging

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from common.audit import client_ip
from common.permissions import KycApproved

from . import services
from .models import CollectionAccount
from .providers import get_payment_provider
from .providers.base import ProviderError

logger = logging.getLogger(__name__)


@csrf_exempt
@require_POST
def payment_webhook(request):
    """Public endpoint called by the payment provider. No login: the signature IS the authentication."""
    raw = request.body  # raw bytes, read before anything touches them
    signature = request.headers.get("x-paystack-signature")
    try:
        result = services.process_webhook(raw, signature)
    except services.InvalidSignature:
        # Save nothing. Log a short line with no body, no signature value, no secrets.
        logger.warning("webhook_rejected reason=bad_signature ip=%s", client_ip(request))
        return HttpResponse(status=401)
    except services.BadPayload:
        return HttpResponse(status=400)
    if result.outcome == "processed" and result.payment_id:
        attempt_split(result.payment_id)
    return JsonResponse({"received": True})  # 200 means "stored safely, stop retrying"


def attempt_split(payment_id):
    """Run the split right after the webhook commits. If anything fails, the recovery job finishes it."""
    from splits.services import NotEligible, run_split

    try:
        run_split(payment_id, trigger="auto")
        from payments.recovery import send_due_transfers

        send_due_transfers()
    except NotEligible:
        logger.info("split_waiting_for_kyc payment=%s", payment_id)
    except Exception:
        logger.exception("split_failed_will_be_retried payment=%s", payment_id)


class CollectionAccountSerializer(serializers.ModelSerializer):
    balance_kobo = serializers.IntegerField(read_only=True)

    class Meta:
        model = CollectionAccount
        fields = ["account_number", "account_name", "bank_name", "balance_kobo"]


class SalaryAccountView(APIView):
    @extend_schema(responses={200: CollectionAccountSerializer})
    def get(self, request):
        from ledger.services import balance, get_user_accounts

        account = CollectionAccount.objects.filter(user=request.user).first()
        if not account:
            return Response({"provisioned": False, "detail": "No salary account yet."}, status=404)
        account.balance_kobo = balance(get_user_accounts(request.user)["salary"])
        return Response(CollectionAccountSerializer(account).data)


class ProvisionSalaryAccountView(APIView):
    throttle_scope = "sensitive"

    def get_permissions(self):
        from rest_framework.permissions import IsAuthenticated

        from common.permissions import EmailVerified

        return [IsAuthenticated(), EmailVerified(), KycApproved()]

    @extend_schema(request=None, responses={200: CollectionAccountSerializer})
    def post(self, request):
        from ledger.services import balance, get_user_accounts

        existing = CollectionAccount.objects.filter(user=request.user).first()
        if existing:
            account = existing
        else:
            provider = get_payment_provider()
            try:
                data = provider.create_collection_account(request.user)
            except ProviderError as exc:
                raise ValidationError({"detail": f"Could not create the salary account right now: {exc}"})
            account = CollectionAccount.objects.create(
                user=request.user, provider=provider.name, account_number=data["account_number"],
                account_name=data["account_name"], bank_name=data["bank_name"],
                provider_customer_code=data.get("customer_code", ""),
            )
        account.balance_kobo = balance(get_user_accounts(request.user)["salary"])
        return Response(CollectionAccountSerializer(account).data)


class RecoveryView(APIView):
    """Called by a free external cron every few minutes. Protected by a shared secret header."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []

    @extend_schema(request=None, responses={200: OpenApiTypes.OBJECT}, auth=[])
    def post(self, request):
        import hmac

        secret = settings.CRON_SECRET
        supplied = request.headers.get("X-Cron-Secret", "")
        if not secret or not hmac.compare_digest(secret, supplied):
            return Response({"detail": "Not authorised."}, status=401)
        from .recovery import run_recovery

        return Response(run_recovery())
