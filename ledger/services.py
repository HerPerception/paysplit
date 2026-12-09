"""Ledger service: the only place that writes movements or computes balances."""
from collections import defaultdict

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce

from .models import Account, Line, Movement


class LedgerError(Exception):
    pass


class InsufficientFunds(LedgerError):
    pass


class UnbalancedMovement(LedgerError):
    pass


def balance(account) -> int:
    """Balance in kobo, always derived from ledger lines."""
    return Line.objects.filter(account=account).aggregate(t=Coalesce(Sum("amount_kobo"), 0))["t"]


def get_external_account() -> Account:
    account, _ = Account.objects.get_or_create(kind=Account.Kind.EXTERNAL, defaults={"name": "External / provider"})
    return account


def get_user_accounts(user) -> dict:
    salary, _ = Account.objects.get_or_create(owner=user, kind=Account.Kind.SALARY, defaults={"name": "Salary account"})
    transit, _ = Account.objects.get_or_create(owner=user, kind=Account.Kind.IN_TRANSIT, defaults={"name": "In transit"})
    return {"salary": salary, "in_transit": transit}


def create_wallet_account(user, name) -> Account:
    return Account.objects.create(owner=user, kind=Account.Kind.WALLET, name=name)


def post_movement(*, reference, type, lines, description="", currency="NGN",
                  salary_payment=None, execution=None, rule=None, transfer=None):
    """Write one balanced movement, once.

    lines: list of (account, signed_amount_kobo). Must sum to zero.
    Returns (movement, created). A repeat call with the same reference returns the existing
    movement and created=False, so retries and crashes are safe.
    """
    combined = defaultdict(int)
    accounts = {}
    for account, amount in lines:
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise LedgerError("Amounts must be integers (kobo).")
        combined[account.pk] += amount
        accounts[account.pk] = account
    combined = {pk: amt for pk, amt in combined.items() if amt != 0}
    if len(combined) < 2:
        raise UnbalancedMovement("A movement needs at least two non-zero lines on different accounts.")
    if sum(combined.values()) != 0:
        raise UnbalancedMovement("Debits must equal credits.")
    if any(a.currency != currency for a in accounts.values()):
        raise LedgerError("Currency mismatch.")

    existing = Movement.objects.filter(reference=reference).first()
    if existing:
        return existing, False

    with transaction.atomic():
        # Lock the accounts being debited (in a fixed order) so two requests cannot both spend the same money.
        debit_ids = sorted(pk for pk, amt in combined.items() if amt < 0 and accounts[pk].kind != Account.Kind.EXTERNAL)
        if debit_ids:
            list(Account.objects.select_for_update().filter(pk__in=debit_ids).order_by("pk"))
        for pk in debit_ids:
            if balance(accounts[pk]) + combined[pk] < 0:
                raise InsufficientFunds(f"Insufficient funds in {accounts[pk]}.")
        try:
            with transaction.atomic():
                movement = Movement.objects.create(
                    reference=reference, type=type, description=description, currency=currency,
                    salary_payment=salary_payment, execution=execution, rule=rule, transfer=transfer,
                )
        except IntegrityError:
            return Movement.objects.get(reference=reference), False
        Line.objects.bulk_create(
            [Line(movement=movement, account=accounts[pk], amount_kobo=amt) for pk, amt in combined.items()]
        )
    return movement, True


def verify_ledger() -> dict:
    """Integrity report used by reconciliation: unbalanced movements and global total."""
    unbalanced = list(
        Movement.objects.annotate(total=Sum("lines__amount_kobo")).exclude(total=0).values_list("reference", flat=True)
    )
    grand_total = Line.objects.aggregate(t=Coalesce(Sum("amount_kobo"), 0))["t"]
    return {"unbalanced_movements": unbalanced, "grand_total_kobo": grand_total}
