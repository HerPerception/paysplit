"""Webhook handling and transfer lifecycle. Provider-agnostic: only talks to the PaymentProvider port."""
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Optional

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from common.audit import audit
from common.notifications import notify
from ledger import services as ledger
from ledger.models import Movement

from .models import CollectionAccount, SalaryPayment, Transfer, TransferAttempt, WebhookEvent
from .providers import get_payment_provider
from .providers.base import (
    T_FAILED, T_NOT_FOUND, T_PENDING, T_REVERSED, T_SUCCESS, ProviderRejected, ProviderUncertain,
)

logger = logging.getLogger(__name__)


class InvalidSignature(Exception):
    pass


class BadPayload(Exception):
    pass


@dataclass
class WebhookResult:
    outcome: str  # processed | duplicate | unmatched | ignored
    payment_id: Optional[int] = None


# --------------------------------------------------------------------------- webhooks
def process_webhook(raw_body: bytes, signature: Optional[str]) -> WebhookResult:
    """Order matters: 1) verify the signature on the raw bytes, 2) only then parse, 3) one transaction."""
    provider = get_payment_provider()
    if not provider.verify_signature(raw_body, signature):
        raise InvalidSignature()
    try:
        payload = json.loads(raw_body)
        if not isinstance(payload, dict):
            raise ValueError
        event = provider.parse_webhook(payload)
    except (ValueError, TypeError, KeyError):
        raise BadPayload()
    if event.kind == "payin":
        return _handle_payin(provider.name, event, payload)
    if event.kind == "transfer":
        return _handle_transfer_event(provider.name, event, payload)
    return WebhookResult("ignored")


def _record_event(provider_name, event, payload):
    """Insert the event. Returns None if we have seen it before (database unique constraint decides)."""
    try:
        with transaction.atomic():
            return WebhookEvent.objects.create(
                provider=provider_name, event_id=event.event_id, event_type=event.event_type, payload=payload
            )
    except IntegrityError:
        return None


def _handle_payin(provider_name, event, payload) -> WebhookResult:
    with transaction.atomic():
        record = _record_event(provider_name, event, payload)
        if record is None:
            return WebhookResult("duplicate")
        account = None
        if event.account_number:
            account = CollectionAccount.objects.select_related("user").filter(account_number=event.account_number).first()
        if account is None and event.customer_code:
            account = CollectionAccount.objects.select_related("user").filter(
                provider_customer_code=event.customer_code
            ).first()
        if account is None:
            record.note = "unmatched_account"
            record.save(update_fields=["note"])
            logger.warning("payin_unmatched event=%s", event.event_id)
            return WebhookResult("unmatched")
        if event.status != "success" or event.amount_kobo <= 0 or event.currency != "NGN":
            record.note = "not_a_valid_successful_ngn_payin"
            record.save(update_fields=["note"])
            return WebhookResult("ignored")
        payment = SalaryPayment.objects.create(
            user=account.user, webhook_event=record, provider=provider_name,
            provider_reference=event.provider_reference, amount_kobo=event.amount_kobo,
        )
        accounts = ledger.get_user_accounts(account.user)
        ledger.post_movement(
            reference=f"{provider_name}:{event.event_id}:credit", type=Movement.Type.CREDIT,
            lines=[(ledger.get_external_account(), -event.amount_kobo), (accounts["salary"], event.amount_kobo)],
            description="Salary received", salary_payment=payment,
        )
        record.processed = True
        record.save(update_fields=["processed"])
        notify(
            account.user, "salary_received", "Salary received",
            f"We received NGN {event.amount_kobo / 100:,.2f} in your PaySplit salary account.",
            key=f"salary:{payment.pk}", email=True,
        )
    return WebhookResult("processed", payment.pk)


def _handle_transfer_event(provider_name, event, payload) -> WebhookResult:
    with transaction.atomic():
        record = _record_event(provider_name, event, payload)
        if record is None:
            return WebhookResult("duplicate")
        transfer = Transfer.objects.filter(reference=event.reference).first()
        if transfer is None:
            record.note = "unmatched_transfer"
            record.save(update_fields=["note"])
            return WebhookResult("unmatched")
        finalize_transfer(transfer.pk, event.status, provider_reference=event.provider_reference)
        record.processed = True
        record.save(update_fields=["processed"])
    return WebhookResult("processed")


# --------------------------------------------------------------------------- finalising a transfer
def finalize_transfer(transfer_id, outcome, provider_reference="", detail=""):
    """Apply a final provider answer ('success' | 'failed' | 'reversed') exactly once.

    Safe to call repeatedly and out of order: a final state never regresses, and conflicts that cannot be
    resolved automatically are flagged needs_review instead of guessed at.
    """
    from splits.services import refresh_execution_status

    with transaction.atomic():
        t = Transfer.objects.select_for_update().select_related("item", "item__execution", "user").get(pk=transfer_id)
        accounts = ledger.get_user_accounts(t.user)
        external = ledger.get_external_account()
        item = t.item
        notice = None

        def conflict(msg):
            t.needs_review = True
            t.last_error = msg[:255]
            t.save(update_fields=["needs_review", "last_error", "updated_at"])
            audit(None, "transfer.status_conflict", target_type="transfer", target_id=t.pk, metadata={"detail": msg})
            logger.error("transfer_status_conflict transfer=%s detail=%s", t.pk, msg)

        if outcome == "success":
            if t.status in (Transfer.Status.SUCCESS, Transfer.Status.REVERSED):
                return t
            if t.status == Transfer.Status.FAILED:
                conflict("provider reports success after we released the funds")
                return t
            ledger.post_movement(
                reference=f"transfer:{t.pk}:settle", type=Movement.Type.SETTLE,
                lines=[(accounts["in_transit"], -t.amount_kobo), (external, t.amount_kobo)],
                description=f"Transfer to {item.destination_name}", transfer=t,
                execution=item.execution, rule=item.rule, salary_payment=item.execution.salary_payment,
            )
            t.status = Transfer.Status.SUCCESS
            item.status = "success"
            notice = ("transfer_success", "Transfer completed",
                      f"NGN {t.amount_kobo / 100:,.2f} was sent to {item.destination_name}.", True)
        elif outcome in ("failed", "reversed"):
            if t.status in (Transfer.Status.FAILED, Transfer.Status.REVERSED):
                return t
            if t.status == Transfer.Status.SUCCESS and outcome == "failed":
                conflict("provider reports failure after success")
                return t
            if t.status == Transfer.Status.SUCCESS:  # money was sent, then the provider reversed it
                ledger.post_movement(
                    reference=f"transfer:{t.pk}:reverse", type=Movement.Type.REVERSAL,
                    lines=[(external, -t.amount_kobo), (accounts["salary"], t.amount_kobo)],
                    description=f"Reversal of transfer to {item.destination_name}", transfer=t,
                    execution=item.execution, rule=item.rule, salary_payment=item.execution.salary_payment,
                )
                t.status = Transfer.Status.REVERSED
            else:  # never completed: give the reserved money back
                ledger.post_movement(
                    reference=f"transfer:{t.pk}:release", type=Movement.Type.RELEASE,
                    lines=[(accounts["in_transit"], -t.amount_kobo), (accounts["salary"], t.amount_kobo)],
                    description=f"Transfer to {item.destination_name} failed, funds returned", transfer=t,
                    execution=item.execution, rule=item.rule, salary_payment=item.execution.salary_payment,
                )
                t.status = Transfer.Status.FAILED
            item.status = "failed"
            item.allocated_kobo = 0
            item.reason = "transfer_reversed" if outcome == "reversed" else "transfer_failed"
            notice = ("transfer_failed", "Transfer failed",
                      f"The transfer of NGN {t.amount_kobo / 100:,.2f} to {item.destination_name} did not go through. "
                      "The money is back in your salary account.", True)
        else:
            raise ValueError(f"unknown outcome {outcome!r}")

        t.finalized_at = timezone.now()
        if provider_reference:
            t.provider_reference = provider_reference
        if detail:
            t.last_error = detail[:255]
        t.save()
        item.save()
        refresh_execution_status(item.execution)
        if notice:
            notify(t.user, notice[0], notice[1], notice[2], key=f"transfer:{t.pk}:{outcome}", email=notice[3])
    return t


# --------------------------------------------------------------------------- sending
def _skip_locked_supported():
    return connection.features.has_select_for_update_skip_locked


def send_transfer(transfer_id):
    """Claim a due transfer, call the provider OUTSIDE any transaction, then record what happened."""
    with transaction.atomic():
        qs = Transfer.objects.select_for_update(skip_locked=True) if _skip_locked_supported() else Transfer.objects.select_for_update()
        t = qs.filter(pk=transfer_id, status__in=[Transfer.Status.PENDING, Transfer.Status.RETRYING]).select_related("beneficiary").first()
        if t is None:
            return None  # someone else has it, or it is no longer due
        t.status = Transfer.Status.PROCESSING
        t.attempts += 1
        t.last_attempt_at = timezone.now()
        t.save(update_fields=["status", "attempts", "last_attempt_at", "updated_at"])
        attempt = TransferAttempt.objects.create(transfer=t, number=t.attempts, outcome="started")
        number, reference, amount, beneficiary = t.attempts, t.reference, t.amount_kobo, t.beneficiary

    provider = get_payment_provider()
    audit(None, "transfer.send", target_type="transfer", target_id=t.pk, metadata={"attempt": number, "amount_kobo": amount})
    try:
        if not beneficiary.recipient_code:
            code = provider.create_recipient(
                name=beneficiary.account_name or beneficiary.name,
                account_number=beneficiary.account_number, bank_code=beneficiary.bank_code,
            )
            beneficiary.recipient_code = code
            beneficiary.save(update_fields=["recipient_code"])
        result = provider.send_transfer(
            reference=reference, amount_kobo=amount, recipient_code=beneficiary.recipient_code,
            reason=beneficiary.narration or "PaySplit transfer",
        )
    except ProviderUncertain as exc:
        # We do not know what happened. Keep the money in transit and reconcile before any retry.
        Transfer.objects.filter(pk=transfer_id).update(status=Transfer.Status.UNKNOWN, last_error=str(exc)[:255])
        TransferAttempt.objects.filter(pk=attempt.pk).update(outcome="uncertain", detail=str(exc)[:255])
        return Transfer.objects.get(pk=transfer_id)
    except ProviderRejected as exc:
        TransferAttempt.objects.filter(pk=attempt.pk).update(outcome="rejected", detail=str(exc)[:255])
        return finalize_transfer(transfer_id, "failed", detail=str(exc))

    TransferAttempt.objects.filter(pk=attempt.pk).update(outcome=result.status)
    if result.status == "success":
        return finalize_transfer(transfer_id, "success", provider_reference=result.provider_reference)
    if result.status == "failed":
        return finalize_transfer(transfer_id, "failed", provider_reference=result.provider_reference)
    Transfer.objects.filter(pk=transfer_id).update(provider_reference=result.provider_reference)  # pending: webhook will finish it
    return Transfer.objects.get(pk=transfer_id)


def reconcile_transfer(transfer_id):
    """Ask the provider what really happened to a stuck transfer, then act on the answer."""
    t = Transfer.objects.get(pk=transfer_id)
    if t.status not in (Transfer.Status.PROCESSING, Transfer.Status.UNKNOWN):
        return t
    provider = get_payment_provider()
    try:
        status = provider.get_transfer_status(t.reference)
    except ProviderUncertain:
        return t  # lookup failed too: stay in transit and try again next pass
    if status == T_SUCCESS:
        return finalize_transfer(t.pk, "success")
    if status == T_FAILED:
        return finalize_transfer(t.pk, "failed")
    if status == T_REVERSED:
        return finalize_transfer(t.pk, "reversed")
    if status == T_NOT_FOUND:
        # The provider never saw it, so resending with the SAME reference cannot double pay.
        if t.attempts >= settings.TRANSFER_MAX_ATTEMPTS:
            return finalize_transfer(t.pk, "failed", detail="gave up after repeated attempts; provider has no record")
        Transfer.objects.filter(pk=t.pk, status__in=[Transfer.Status.PROCESSING, Transfer.Status.UNKNOWN]).update(
            status=Transfer.Status.RETRYING
        )
        return Transfer.objects.get(pk=t.pk)
    return t  # still pending at the provider


def new_transfer_reference() -> str:
    return f"ps-{uuid.uuid4().hex}"  # lowercase letters and digits, 35 chars (VERIFY against provider reference rules)
