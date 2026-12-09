import json
import logging

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from users.models import KycStatus, User

from . import services
from .models import KycRecord
from .providers import get_verification_provider
from .providers.base import KycProviderError

logger = logging.getLogger(__name__)


class StartKycSerializer(serializers.Serializer):
    id_type = serializers.ChoiceField(choices=["bvn", "nin"])
    id_number = serializers.RegexField(r"^\d{11}$", write_only=True, error_messages={"invalid": "Must be 11 digits."})


class StartKycView(APIView):
    throttle_scope = "sensitive"

    @extend_schema(request=StartKycSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        user = request.user
        if user.country != "NG" or not user.phone:
            raise ValidationError({"detail": "Set your country (NG) and phone number first. Only Nigeria is supported in this version."})
        if user.kyc_status == KycStatus.APPROVED:
            return Response({"kyc_status": user.kyc_status})
        ser = StartKycSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        id_type, number = ser.validated_data["id_type"], ser.validated_data["id_number"]
        provider = get_verification_provider()
        try:
            result = provider.start_kyc(user, id_type, number)
        except KycProviderError as exc:
            raise ValidationError({"detail": str(exc)})
        KycRecord.objects.create(
            user=user, provider=provider.name, id_type=id_type, id_last4=number[-4:],
            provider_reference=result.provider_reference, status=result.status, detail=result.detail[:200],
        )
        services.apply_status(user, result.status, detail=result.detail, request=request)
        return Response({"kyc_status": user.kyc_status, "detail": result.detail})


class KycStatusView(APIView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        records = KycRecord.objects.filter(user=request.user)[:5]
        return Response({
            "kyc_status": request.user.kyc_status,
            "attempts": [{"id_type": r.id_type, "id_last4": r.id_last4, "status": r.status, "at": r.created_at} for r in records],
        })


class AdminKycOverrideSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=KycStatus.values)


class AdminKycOverrideView(APIView):
    """Demo helper. Disabled unless ENABLE_ADMIN_KYC_OVERRIDE=true. Audited."""

    permission_classes = [IsAdminUser]

    @extend_schema(request=AdminKycOverrideSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, user_id):
        if not settings.ENABLE_ADMIN_KYC_OVERRIDE:
            raise PermissionDenied("KYC override is disabled.")
        ser = AdminKycOverrideSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user = generics_get_user(user_id)
        services.apply_status(user, ser.validated_data["status"], actor=request.user, detail="admin override", request=request)
        return Response({"user_id": user.pk, "kyc_status": user.kyc_status})


def generics_get_user(user_id):
    from rest_framework.generics import get_object_or_404

    return get_object_or_404(User.objects.all(), pk=user_id)


@csrf_exempt
@require_POST
def kyc_webhook(request):
    """Provider callback for asynchronous verification results. Signature is the authentication."""
    raw = request.body
    provider = get_verification_provider()
    if not provider.verify_signature(raw, request.headers.get("x-signature")):
        logger.warning("kyc_webhook_rejected reason=bad_signature")
        return HttpResponse(status=401)
    try:
        payload = json.loads(raw)
    except ValueError:
        return HttpResponse(status=400)
    for update in provider.handle_webhook(payload):
        record = KycRecord.objects.filter(provider_reference=update.provider_reference).select_related("user").first()
        if record and update.status in KycStatus.values:
            record.status = update.status
            record.save(update_fields=["status", "updated_at"])
            services.apply_status(record.user, update.status, detail=update.detail)
    return JsonResponse({"received": True})
