import logging

from django.db import transaction

from common.audit import audit
from common.notifications import notify
from users.models import KycStatus

logger = logging.getLogger(__name__)

MESSAGES = {
    KycStatus.APPROVED: ("Verification approved", "Your identity is verified. You can now activate rules and receive salary."),
    KycStatus.REJECTED: ("Verification rejected", "We could not verify your identity. Check your details and try again."),
    KycStatus.ACTION_REQUIRED: ("Action required", "We need more information to verify your identity."),
    KycStatus.PENDING_REVIEW: ("Verification under review", "Your verification is being reviewed."),
}


def apply_status(user, new_status, *, actor=None, detail="", request=None):
    """The ONLY place KYC status changes. Audits, notifies, and releases any waiting salary on approval."""
    old = user.kyc_status
    if old == new_status:
        return user
    user.kyc_status = new_status
    user.save(update_fields=["kyc_status"])
    audit(actor or user, "kyc.status_changed", target_type="user", target_id=user.pk,
          metadata={"from": old, "to": new_status, "detail": detail[:100]}, request=request)
    if new_status in MESSAGES:
        title, body = MESSAGES[new_status]
        notify(user, "kyc_result", title, body, key=f"kyc:{user.pk}:{new_status}:{old}", email=True)
    if new_status == KycStatus.APPROVED:
        transaction.on_commit(lambda: _release_waiting_salary(user.pk))
    return user


def _release_waiting_salary(user_id):
    from payments.recovery import send_due_transfers
    from splits.services import run_pending_splits_for_user
    from users.models import User

    try:
        run_pending_splits_for_user(User.objects.get(pk=user_id))
        send_due_transfers()
    except Exception:
        logger.exception("release_waiting_salary_failed user=%s", user_id)  # the recovery job will retry
