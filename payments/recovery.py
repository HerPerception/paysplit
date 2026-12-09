"""Recovery jobs: the safety net that runs every few minutes (cron). The webhook is the real trigger.

Every job is safe to run twice or concurrently: rows are claimed with row locks and the database's
unique constraints make a second attempt a no-op.
"""
import datetime
import logging

from django.conf import settings
from django.utils import timezone

from .models import SalaryPayment, Transfer
from .services import reconcile_transfer, send_transfer

logger = logging.getLogger(__name__)


def finish_stuck_splits():
    """Salary credited but no split yet (crash, outage, or KYC approved after the money arrived)."""
    from splits.services import NotEligible, run_split

    cutoff = timezone.now() - datetime.timedelta(seconds=settings.SPLIT_GRACE_SECONDS)
    ids = list(
        SalaryPayment.objects.filter(execution__isnull=True, created_at__lte=cutoff, user__kyc_status="approved")
        .order_by("created_at").values_list("pk", flat=True)
    )
    done = 0
    for pk in ids:
        try:
            run_split(pk, trigger="auto")
            done += 1
        except NotEligible:
            pass
        except Exception:
            logger.exception("recovery_split_failed payment=%s", pk)
    return done


def send_due_transfers():
    ids = list(
        Transfer.objects.filter(status__in=[Transfer.Status.PENDING, Transfer.Status.RETRYING])
        .order_by("created_at").values_list("pk", flat=True)
    )
    sent = 0
    for pk in ids:
        try:
            if send_transfer(pk):
                sent += 1
        except Exception:
            logger.exception("recovery_send_failed transfer=%s", pk)
    return sent


def reconcile_stuck_transfers():
    cutoff = timezone.now() - datetime.timedelta(seconds=settings.RECONCILE_AFTER_SECONDS)
    ids = list(
        Transfer.objects.filter(status__in=[Transfer.Status.PROCESSING, Transfer.Status.UNKNOWN], last_attempt_at__lte=cutoff)
        .values_list("pk", flat=True)
    )
    for pk in ids:
        try:
            reconcile_transfer(pk)
        except Exception:
            logger.exception("recovery_reconcile_failed transfer=%s", pk)
    return len(ids)


def send_reminders():
    """One reminder per user per month: 'your salary is expected tomorrow'. Deduplicated by key."""
    import calendar

    from common.notifications import notify
    from users.models import User

    today = timezone.localdate()
    tomorrow = today + datetime.timedelta(days=1)
    count = 0
    for user in User.objects.filter(expected_salary_day__isnull=False, is_active=True, kyc_status="approved"):
        last_day = calendar.monthrange(tomorrow.year, tomorrow.month)[1]
        if min(user.expected_salary_day, last_day) == tomorrow.day:
            if notify(
                user, "salary_expected", "Salary expected tomorrow",
                "Your salary is expected tomorrow. Your split runs automatically once it is confirmed.",
                key=f"expected:{tomorrow:%Y-%m}", email=True,
            ):
                count += 1
    return count


def run_recovery():
    # Order matters: finish splits first (creates transfers), then send, then reconcile what is stuck.
    return {
        "splits_finished": finish_stuck_splits(),
        "transfers_sent": send_due_transfers(),
        "transfers_reconciled": reconcile_stuck_transfers(),
        "reminders_sent": send_reminders(),
    }
