"""The split engine: pure integer logic, no database, no provider calls.

Rules (see docs/specs/01-money-and-split-engine.md):
  * rules run by priority (1 first); ties go to the earlier-created rule
  * percentages are taken from the ORIGINAL salary amount, in basis points, rounded DOWN
  * a rule that cannot be paid in full is skipped, never partly paid
  * whatever is left stays in the salary account
"""
from dataclasses import dataclass, field
from typing import Optional

FIXED = "fixed"
PERCENT = "percent"
ALLOCATED = "allocated"
SKIPPED = "skipped"
INSUFFICIENT = "insufficient_funds"

BPS_DENOMINATOR = 10_000


@dataclass(frozen=True)
class RuleSpec:
    id: int
    method: str
    priority: int
    created_order: float  # any sortable value: a timestamp or a counter
    fixed_amount_kobo: Optional[int] = None
    percent_bps: Optional[int] = None


@dataclass(frozen=True)
class ItemResult:
    rule_id: int
    requested_kobo: int
    available_kobo: int
    allocated_kobo: int
    status: str
    reason: str = ""


@dataclass
class SplitPlan:
    items: list = field(default_factory=list)
    remaining_kobo: int = 0


def _check_int(name, value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer number of kobo")
    if value < 0:
        raise ValueError(f"{name} cannot be negative")


def requested_amount(rule: RuleSpec, salary_kobo: int) -> int:
    if rule.method == FIXED:
        _check_int("fixed_amount_kobo", rule.fixed_amount_kobo)
        return rule.fixed_amount_kobo
    if rule.method == PERCENT:
        _check_int("percent_bps", rule.percent_bps)
        return (salary_kobo * rule.percent_bps) // BPS_DENOMINATOR  # floor division: always rounds down
    raise ValueError(f"unknown method {rule.method!r}")


def compute_split(salary_kobo: int, available_kobo: int, rules) -> SplitPlan:
    """salary_kobo is the percentage base. available_kobo is what can actually be handed out."""
    _check_int("salary_kobo", salary_kobo)
    _check_int("available_kobo", available_kobo)
    remaining = available_kobo
    plan = SplitPlan()
    for rule in sorted(rules, key=lambda r: (r.priority, r.created_order, r.id)):
        requested = requested_amount(rule, salary_kobo)
        if requested <= 0:
            plan.items.append(ItemResult(rule.id, requested, remaining, 0, SKIPPED, "nothing_to_allocate"))
        elif requested <= remaining:
            plan.items.append(ItemResult(rule.id, requested, remaining, requested, ALLOCATED))
            remaining -= requested
        else:
            plan.items.append(ItemResult(rule.id, requested, remaining, 0, SKIPPED, INSUFFICIENT))
    plan.remaining_kobo = remaining
    return plan


def overall_status(item_statuses) -> str:
    """item_statuses: strings from {'success','pending','failed','skipped'}. Returns an execution status."""
    statuses = list(item_statuses)
    if any(s == "pending" for s in statuses):
        return "pending"
    bad = sum(1 for s in statuses if s in ("failed", "skipped"))
    good = sum(1 for s in statuses if s == "success")
    if bad == 0:
        return "successful"
    return "partially_completed" if good > 0 else "failed"
