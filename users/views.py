from django.conf import settings
from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.generics import RetrieveUpdateAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView

from common.audit import audit
from common.notifications import send_email

from .models import User
from .serializers import (
    EmailOnlySerializer, LoginSerializer, MeSerializer, PasswordResetConfirmSerializer,
    RegisterSerializer, VerifyEmailSerializer,
)
from .tokens import make_reset_pair, make_verify_token, read_reset_pair, read_verify_token

GENERIC = {"detail": "If the details are valid, a message has been sent to the email address."}


def _send_verification(user):
    token = make_verify_token(user)
    link = f"{settings.FRONTEND_URL}/verify-email?token={token}"
    send_email(
        user.email,
        "Verify your PaySplit email",
        f"Hi {user.first_name},\n\nVerify your email: {link}\n\nThis link expires in 24 hours.",
    )


class RegisterView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "auth"

    @extend_schema(request=RegisterSerializer, responses={201: OpenApiTypes.OBJECT}, auth=[])
    def post(self, request):
        ser = RegisterSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        # Same response whether or not the email exists, so accounts cannot be enumerated.
        if not User.objects.filter(email=data["email"]).exists():
            user = User.objects.create_user(
                email=data["email"], password=data["password"],
                first_name=data["first_name"], last_name=data["last_name"],
            )
            audit(user, "auth.register", target_type="user", target_id=user.pk, request=request)
            _send_verification(user)
        return Response(GENERIC, status=status.HTTP_201_CREATED)


class VerifyEmailView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "auth"

    @extend_schema(request=VerifyEmailSerializer, responses={200: OpenApiTypes.OBJECT}, auth=[])
    def post(self, request):
        ser = VerifyEmailSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user = read_verify_token(ser.validated_data["token"])
        if not user:
            raise ValidationError({"token": "Invalid or expired verification token."})
        if not user.email_verified:
            user.email_verified = True
            user.save(update_fields=["email_verified"])
            audit(user, "auth.email_verified", target_type="user", target_id=user.pk, request=request)
        return Response({"detail": "Email verified."})


class ResendVerificationView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "auth"

    @extend_schema(request=EmailOnlySerializer, responses={200: OpenApiTypes.OBJECT}, auth=[])
    def post(self, request):
        ser = EmailOnlySerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user = User.objects.filter(email=ser.validated_data["email"].lower(), email_verified=False).first()
        if user:
            _send_verification(user)
        return Response(GENERIC)


class LoginView(TokenObtainPairView):
    serializer_class = LoginSerializer
    throttle_scope = "auth"
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)  # raises on bad credentials
        user = User.objects.filter(email=str(request.data.get("email", "")).strip().lower()).first()
        if user:
            audit(user, "auth.login", target_type="user", target_id=user.pk, request=request)
        return response


class PasswordResetRequestView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "auth"

    @extend_schema(request=EmailOnlySerializer, responses={200: OpenApiTypes.OBJECT}, auth=[])
    def post(self, request):
        ser = EmailOnlySerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user = User.objects.filter(email=ser.validated_data["email"].lower(), is_active=True).first()
        if user:
            uid, token = make_reset_pair(user)
            link = f"{settings.FRONTEND_URL}/reset-password?uid={uid}&token={token}"
            send_email(user.email, "Reset your PaySplit password", f"Reset your password: {link}")
        return Response(GENERIC)


class PasswordResetConfirmView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "auth"

    @extend_schema(request=PasswordResetConfirmSerializer, responses={200: OpenApiTypes.OBJECT}, auth=[])
    def post(self, request):
        ser = PasswordResetConfirmSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user = read_reset_pair(ser.validated_data["uid"], ser.validated_data["token"])
        if not user:
            raise ValidationError({"token": "Invalid or expired reset link."})
        try:
            password_validation.validate_password(ser.validated_data["new_password"], user)
        except DjangoValidationError as exc:
            raise ValidationError({"new_password": list(exc.messages)})
        user.set_password(ser.validated_data["new_password"])
        user.save(update_fields=["password"])
        audit(user, "auth.password_reset", target_type="user", target_id=user.pk, request=request)
        return Response({"detail": "Password updated."})


class MeView(RetrieveUpdateAPIView):
    serializer_class = MeSerializer
    http_method_names = ["get", "patch", "head", "options"]

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated()]  # lets clients show "please verify your email"
        return super().get_permissions()

    def get_object(self):
        return self.request.user
