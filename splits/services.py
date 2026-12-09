"""Runs the split engine against a salary payment and writes the results (ledger, items, transfers)."""
import logging

from django.db import transaction
from django.utils import timezone

from common.notifications import notify
from ledger import services as ledger
from ledger.models import Account, Movement
from payments.models import SalaryPayment, Transfer
from payments.services import new_transfer_reference
from users.models import KycStatus

from . import engine
from .models import SplitExecution, SplitExecutionItem, SplitRule

logger = logging.getLogger(__name__)


class NotEligible(Exception):
    """User may not move money yet (KYC not approved, or account inactive)."""


def is_eligible(user) -> bool:
    return bool(user.is_active and user.kyc_status == KycStatus.APPROVED)


def _specs(rules):
    return [
        engine.RuleSpec(
            id=r.pk, method=r.method, priority=r.priority, created_order=r.created_at.timestamp(),
            fixed_amount_kobo=r.fixed_amount_kobo, percent_bps=r.percent_bps,
        )
        for r in rules
    ]


def _destination_available(rule) -> bool:
    dest = rule.destination
    return dest is not None and not dest.is_deleted


def active_rules(user):
    return list(SplitRule.objects.filter(user=user, status=SplitRule.Status.ACTIVE).select_related("wallet", "beneficiary"))


def preview_split(user, salary_kobo: int):
    """What WOULD happen for a given salary. Pure read, no writes. Used by 'Run Now' review and rule screens."""
    rules = active_rules(user)
    usable = [r for r in rules if _destination_available(r)]
    plan = engine.compute_split(salary_kobo, salary_kobo, _specs(usable))
    by_id = {r.pk: r for r in rules}
    rows = []
    for item in plan.items:
        rule = by_id[item.rule_id]
        rows.append({
            "rule_id": rule.pk, "rule_name": rule.name, "destination_type": rule.destination_type,
            "destination_name": rule.destination.name, "priority": rule.priority,
            "requested_kobo": item.requested_kobo, "allocated_kobo": item.allocated_kobo,
            "status": item.status, "reason": item.reason,
        })
    return {"salary_kobo": salary_kobo, "items": rows, "remaining_kobo": plan.remaining_kobo}


def run_split(payment_id, trigger="auto"):
    """Split one salary payment. Idempotent: a payment is split at most once (DB one-to-one constraint
    plus a row lock). Everything happens in ONE transaction, so a crash leaves nothing half-done and the
    recovery job simply runs it again. Returns (execution, created)."""
    with transaction.atomic():
        payment = SalaryPayment.objects.select_for_update().select_related("user").get(pk=payment_id)
        existing = SplitExecution.objects.filter(salary_payment=payment).first()
        if existing:
            return existing, False
        user = payment.user
        if not is_eligible(user):
            raise NotEligible()

        accounts = ledger.get_user_accounts(user)
        Account.objects.select_for_update().get(pk=accounts["salary"].pk)
        available = min(payment.amount_kobo, ledger.balance(accounts["salary"]))

        rules = active_rules(user)
        usable = [r for r in rules if _destination_available(r)]
        unusable = [r for r in rules if not _destination_available(r)]
        plan = engine.compute_split(payment.amount_kobo, available, _specs(usable))
        by_id = {r.pk: r for r in usable}

        execution = SplitExecution.objects.create(
            reference=f"exec:{payment.pk}", user=user, salary_payment=payment, trigger=trigger,
            salary_amount_kobo=payment.amount_kobo,
        )

        for result in plan.items:
            rule = by_id[result.rule_id]
            dest = rule.destination
            item = SplitExecutionItem(
                execution=execution, rule=rule, rule_name=rule.name, destination_type=rule.destination_type,
                destination_name=dest.name, priority=rule.priority, requested_kobo=result.requested_kobo,
                available_kobo=result.available_kobo, reason=result.reason,
            )
            if result.status == engine.SKIPPED:
                item.status = SplitExecutionItem.Status.SKIPPED
                item.save()
                continue
            amount = result.allocated_kobo
            item.allocated_kobo = amount
            if rule.wallet_id:
                item.status = SplitExecutionItem.Status.SUCCESS
                item.save()
                ledger.post_movement(
                    reference=f"{execution.reference}:rule:{rule.pk}:allocate", type=Movement.Type.ALLOCATE,
                    lines=[(accounts["salary"], -amount), (rule.wallet.account, amount)],
                    description=f"Allocation to {dest.name}", salary_payment=payment, execution=execution, rule=rule,
                )
            else:
                item.status = SplitExecutionItem.Status.PENDING
                item.save()
                transfer = Transfer.objects.create(
                    user=user, beneficiary=rule.beneficiary, item=item, amount_kobo=amount,
                    reference=new_transfer_reference(),
                )
                # Reserve the money NOW so no other rule or Run Now can spend it while the transfer is in flight.
                ledger.post_movement(
                    reference=f"{execution.reference}:rule:{rule.pk}:reserve", type=Movement.Type.RESERVE,
                    lines=[(accounts["salary"], -amount), (accounts["in_transit"], amount)],
                    description=f"Transfer to {dest.name} reserved", salary_payment=payment, execution=execution,
                    rule=rule, transfer=transfer,
                )

        for rule in unusable:
            dest = rule.destination
            SplitExecutionItem.objects.create(
                execution=execution, rule=rule, rule_name=rule.name, destination_type=rule.destination_type,
                destination_name=dest.name if dest else "removed destination", priority=rule.priority,
                requested_kobo=0, status=SplitExecutionItem.Status.SKIPPED, reason="destination_unavailable",
            )

        refresh_execution_status(execution)
        execution.refresh_from_db()
        skipped = execution.items.filter(status="skipped").count()
        notify(
            user, "split_executed", "Salary split executed",
            f"Your salary split finished with status: {execution.status.replace('_', ' ')}."
            + (f" {skipped} rule(s) were skipped (see the split details)." if skipped else ""),
            key=f"split:{execution.pk}", email=True,
        )
    return execution, True


def refresh_execution_status(execution):
    """Recompute totals and the overall status from the items. Called whenever an item changes."""
    items = list(execution.items.all())
    execution.status = engine.overall_status(i.status for i in items)
    committed = sum(i.allocated_kobo for i in items if i.status in ("success", "pending"))
    execution.allocated_kobo = committed
    execution.remaining_kobo = execution.salary_amount_kobo - committed
    if execution.status != "pending" and execution.completed_at is None:
        execution.completed_at = timezone.now()
    execution.save(update_fields=["status", "allocated_kobo", "remaining_kobo", "completed_at"])
    return execution


def run_pending_splits_for_user(user, trigger="auto"):
    """Split every salary payment of this user that has no execution yet, oldest first."""
    results = []
    ids = list(
        SalaryPayment.objects.filter(user=user, execution__isnull=True).order_by("created_at").values_list("pk", flat=True)
    )
    for pk in ids:
        execution, _ = run_split(pk, trigger=trigger)
        results.append(execution)
    return results
