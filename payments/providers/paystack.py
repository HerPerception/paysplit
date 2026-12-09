"""Paystack adapter.

IMPORTANT: written from Paystack's public docs but NOT yet exercised against the live sandbox.
Every endpoint, field name and event shape marked VERIFY below must be checked against the current
docs (https://paystack.com/docs/api/) before you rely on it.
"""
import hashlib
import hmac
import json
import logging

import requests
from django.conf import settings

from .base import (
    T_FAILED, T_NOT_FOUND, T_PENDING, T_REVERSED, T_SUCCESS, NormalizedEvent, PaymentProvider,
    ProviderRejected, ProviderUncertain, TransferResult,
)

logger = logging.getLogger(__name__)
TIMEOUT = 15


class PaystackProvider(PaymentProvider):
    name = "paystack"

    def __init__(self, secret=None):
        self.secret = secret if secret is not None else settings.PAYSTACK_SECRET_KEY
        self.base = settings.PAYSTACK_BASE_URL.rstrip("/")

    # ---- HTTP helper ----------------------------------------------------
    def _request(self, method, path, *, expect_404=False, **kwargs):
        try:
            resp = requests.request(
                method, f"{self.base}{path}", headers={"Authorization": f"Bearer {self.secret}"}, timeout=TIMEOUT, **kwargs
            )
        except (requests.Timeout, requests.ConnectionError) as exc:
            raise ProviderUncertain(f"network error: {exc.__class__.__name__}") from exc
        if resp.status_code == 404 and expect_404:
            return None
        if resp.status_code >= 500 or resp.status_code == 429:
            raise ProviderUncertain(f"provider error {resp.status_code}")
        try:
            body = resp.json()
        except ValueError:
            raise ProviderUncertain("unreadable provider response")
        if resp.status_code >= 400 or not body.get("status"):
            raise ProviderRejected(str(body.get("message", "rejected"))[:200])
        return body.get("data")

    # ---- Collection (virtual) account ----------------------------------
    def create_collection_account(self, user):
        # VERIFY: customer creation, then dedicated account creation for that customer.
        customer = self._request(
            "POST", "/customer",
            json={"email": user.email, "first_name": user.first_name, "last_name": user.last_name, "phone": user.phone},
        )
        code = customer["customer_code"]
        account = self._request(
            "POST", "/dedicated_account",
            json={"customer": code, "preferred_bank": settings.PAYSTACK_PREFERRED_BANK},
        )
        return {
            "account_number": account["account_number"],
            "account_name": account["account_name"],
            "bank_name": (account.get("bank") or {}).get("name", ""),
            "customer_code": code,
        }

    # ---- Beneficiaries ----------------------------------------------------
    def list_banks(self):
        data = self._request("GET", "/bank", params={"country": "nigeria", "perPage": 100})
        return [{"code": b["code"], "name": b["name"]} for b in data]

    def resolve_account(self, account_number, bank_code):
        data = self._request("GET", "/bank/resolve", params={"account_number": account_number, "bank_code": bank_code})
        return data["account_name"]

    def create_recipient(self, *, name, account_number, bank_code):
        data = self._request(
            "POST", "/transferrecipient",
            json={"type": "nuban", "name": name, "account_number": account_number, "bank_code": bank_code, "currency": "NGN"},
        )
        return data["recipient_code"]

    # ---- Transfers --------------------------------------------------------
    def send_transfer(self, *, reference, amount_kobo, recipient_code, reason):
        # VERIFY: reference rules (lowercase letters, digits, dash, underscore; 16-50 chars) and OTP setting.
        data = self._request(
            "POST", "/transfer",
            json={"source": "balance", "amount": amount_kobo, "recipient": recipient_code,
                  "reason": reason[:100], "reference": reference},
        )
        status = (data or {}).get("status", "")
        code = (data or {}).get("transfer_code", "")
        if status == "success":
            return TransferResult("success", code)
        if status in ("failed", "reversed"):
            return TransferResult("failed", code)
        if status == "otp":
            logger.error("transfer_requires_otp: disable transfer OTP in the Paystack dashboard")
        return TransferResult("pending", code)

    def get_transfer_status(self, reference):
        data = self._request("GET", f"/transfer/verify/{reference}", expect_404=True)
        if data is None:
            return T_NOT_FOUND
        status = data.get("status", "")
        if status == "success":
            return T_SUCCESS
        if status == "failed":
            return T_FAILED
        if status == "reversed":
            return T_REVERSED
        return T_PENDING

    # ---- Webhooks ---------------------------------------------------------
    def verify_signature(self, raw_body, signature):
        # Paystack signs the raw body with HMAC-SHA512 using the secret key (header x-paystack-signature). VERIFY.
        if not signature or not self.secret:
            return False
        expected = hmac.new(self.secret.encode(), raw_body, hashlib.sha512).hexdigest()
        return hmac.compare_digest(expected, signature.strip().lower())

    def parse_webhook(self, payload):
        event = str(payload.get("event", ""))
        data = payload.get("data") or {}
        event_id = f"{event}:{data.get('id', '')}"
        if event == "charge.success":
            # VERIFY: shape of a dedicated-account (bank transfer) payment event.
            auth = data.get("authorization") or {}
            customer = data.get("customer") or {}
            meta = data.get("metadata") or {}
            if data.get("channel") != "dedicated_nuban":
                return NormalizedEvent(kind="ignored", event_type=event, event_id=event_id)
            return NormalizedEvent(
                kind="payin", event_id=event_id, event_type=event,
                reference=str(data.get("reference", "")), provider_reference=str(data.get("reference", "")),
                amount_kobo=int(data.get("amount", 0)), currency=str(data.get("currency", "NGN")),
                status="success" if data.get("status") == "success" else str(data.get("status", "")),
                account_number=str(auth.get("receiver_bank_account_number") or meta.get("receiver_account_number") or ""),
                customer_code=str(customer.get("customer_code", "")),
            )
        if event in ("transfer.success", "transfer.failed", "transfer.reversed"):
            return NormalizedEvent(
                kind="transfer", event_id=event_id, event_type=event,
                reference=str(data.get("reference", "")), provider_reference=str(data.get("transfer_code", "")),
                amount_kobo=int(data.get("amount", 0)), status=event.split(".")[1],
            )
        return NormalizedEvent(kind="ignored", event_type=event, event_id=event_id)

    def build_test_payin(self, *, account_number, customer_code, amount_kobo, event_id):
        """Builds a signed charge.success event so the admin test pay-in runs through the SAME webhook path."""
        payload = {
            "event": "charge.success",
            "data": {
                "id": event_id, "reference": f"admin-test-{event_id}", "amount": amount_kobo, "currency": "NGN",
                "status": "success", "channel": "dedicated_nuban",
                "customer": {"customer_code": customer_code},
                "authorization": {"receiver_bank_account_number": account_number},
            },
        }
        raw = json.dumps(payload, separators=(",", ":")).encode()
        return raw, hmac.new(self.secret.encode(), raw, hashlib.sha512).hexdigest()
