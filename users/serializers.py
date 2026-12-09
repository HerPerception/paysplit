import re

from django.contrib.auth import password_validation
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from .models import User


class RegisterSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(max_length=100)
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, style={"input_type": "password"})
    confirm_password = serializers.CharField(write_only=True, style={"input_type": "password"})

    def validate_email(self, value):
        return value.strip().lower()

    def validate(self, attrs):
        if attrs["password"] != attrs["confirm_password"]:
            raise serializers.ValidationError({"confirm_password": "Passwords do not match."})
        password_validation.validate_password(
            attrs["password"], User(email=attrs["email"], first_name=attrs["first_name"], last_name=attrs["last_name"])
        )
        return attrs


class LoginSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        attrs = dict(attrs)
        attrs[self.username_field] = str(attrs.get(self.username_field, "")).strip().lower()
        return super().validate(attrs)


class VerifyEmailSerializer(serializers.Serializer):
    token = serializers.CharField()


class EmailOnlySerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    new_password = serializers.CharField(write_only=True)


NG_PHONE = re.compile(r"^(\+234|0)[789][01]\d{8}$")
E164 = re.compile(r"^\+\d{7,15}$")


class MeSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = [
            "id", "email", "first_name", "last_name", "phone", "country",
            "expected_salary_day", "email_verified", "kyc_status", "is_staff",
        ]
        read_only_fields = ["id", "email", "email_verified", "kyc_status", "is_staff"]

    def validate_country(self, value):
        value = value.strip().upper()
        if value and len(value) != 2:
            raise serializers.ValidationError("Use a 2-letter country code, e.g. NG.")
        return value

    def validate(self, attrs):
        country = attrs.get("country", self.instance.country if self.instance else "")
        phone = attrs.get("phone", self.instance.phone if self.instance else "")
        if phone:
            phone = phone.replace(" ", "")
            ok = bool(NG_PHONE.match(phone)) if country == "NG" else bool(E164.match(phone))
            if not ok:
                raise serializers.ValidationError({"phone": "Invalid phone number for the selected country."})
            attrs["phone"] = phone
        return attrs
