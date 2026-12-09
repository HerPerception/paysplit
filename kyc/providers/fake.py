"""Offline provider for tests and demos ONLY. Never enable in production.
Magic ID numbers: 11111111111 approves, 00000000000 rejects, anything else goes to pending review."""
import hashlib
import hmac

from users.models import KycStatus

from .base import VerificationProvider, VerificationResult, VerificationUpdate


class FakeVerificationProvider(VerificationProvider):
    name = "fake"

    def start_kyc(self, user, id_type, id_number):
        ref = f"fake-kyc-{user.pk}-{id_number[-4:]}"
        if id_number == "11111111111":
            return VerificationResult(KycStatus.APPROVED, ref)
        if id_number == "00000000000":
            return VerificationResult(KycStatus.REJECTED, ref, "Identity could not be verified.")
        return VerificationResult(KycStatus.PENDING_REVIEW, ref)

    def verify_signature(self, raw_body, signature):
        from django.conf import settings

        secret = settings.KYC_WEBHOOK_SECRET
        if not secret or not signature:
            return False
        return hmac.compare_digest(hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest(), signature)

    def handle_webhook(self, payload):
        return [VerificationUpdate(str(payload.get("reference", "")), str(payload.get("status", "")))]
