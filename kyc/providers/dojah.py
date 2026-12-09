"""Dojah adapter (Nigeria: BVN or NIN lookup).

IMPORTANT: written from memory of Dojah's public docs and NOT run against their sandbox.
VERIFY every URL, header name and response field below in the current docs before relying on it.
Liveness is NOT implemented here: with KYC_LIVENESS_REQUIRED=false an identity match approves the user.
If your assessment needs liveness, add a second step behind this same interface and keep the user at
'in_progress' until the provider confirms it.
"""
import logging

import requests
from django.conf import settings

from users.models import KycStatus

from .base import KycProviderError, VerificationProvider, VerificationResult

logger = logging.getLogger(__name__)


def _norm(s):
    return "".join(ch for ch in (s or "").lower() if ch.isalpha())


class DojahProvider(VerificationProvider):
    name = "dojah"

    def _headers(self):
        return {"Authorization": settings.DOJAH_SECRET_KEY, "AppId": settings.DOJAH_APP_ID}

    def start_kyc(self, user, id_type, id_number):
        path, param = ("/api/v1/kyc/bvn", "bvn") if id_type == "bvn" else ("/api/v1/kyc/nin", "nin")  # VERIFY
        try:
            resp = requests.get(
                f"{settings.DOJAH_BASE_URL.rstrip('/')}{path}", params={param: id_number}, headers=self._headers(), timeout=20
            )
        except requests.RequestException as exc:
            raise KycProviderError("Verification service unavailable.") from exc
        if resp.status_code >= 500:
            raise KycProviderError("Verification service unavailable.")
        if resp.status_code >= 400:
            return VerificationResult(KycStatus.ACTION_REQUIRED, "", "Identity number not recognised.")
        entity = (resp.json() or {}).get("entity") or {}  # VERIFY response shape
        first, last = _norm(entity.get("first_name")), _norm(entity.get("last_name"))
        if first and last and first == _norm(user.first_name) and last == _norm(user.last_name):
            status = KycStatus.IN_PROGRESS if settings.KYC_LIVENESS_REQUIRED else KycStatus.APPROVED
            return VerificationResult(status, id_number[-4:])
        return VerificationResult(KycStatus.PENDING_REVIEW, id_number[-4:], "Name does not match; manual review required.")
