# 04: Scheduler and Pay Cycles

## What triggers a split (DECIDED, PRD FR-08, FR-18)
- A **confirmed** salary payment triggers the automatic split, right after the webhook commits.
- The expected salary date never triggers a split. It only drives display ("next expected salary") and reminders.
- Run Now is a manual trigger (below).

## What the scheduler is for (DECIDED role, RECOMMENDED mechanism)
It is a safety net that runs every few minutes, not the main trigger. Jobs:
1. **Finish stuck splits:** salary credited but split incomplete (crash, outage).
2. **Reconcile pending and unknown transfers** with the provider by reference.
3. **Retry transfers that are safe to retry** (same reference, after provider status check).
4. **Reminders and summaries:** upcoming expected salary, salary not received by the expected date, monthly summary.
A few minutes of delay is acceptable (engineer's decision). Normal operation completes the split within seconds of the webhook.

## Mechanism (RECOMMENDED)
- Each job is a Django management command. Call each command (or one protected endpoint) from a free external cron every few minutes. Protect any endpoint with a secret.
- No Celery, no Redis, no in-process scheduler (it dies when free hosts sleep, and runs twice with two copies).
- Writeup line: lightweight scheduler instead of Celery because the jobs are recovery jobs, delay is acceptable, and idempotency is enforced by the database.

## Never run twice (DECIDED principle)
- **Claim before work:** a job locks the row it is processing (row-level lock, skipping rows other workers hold) so two workers do not process the same item at once.
- **Unique constraint:** one split execution per salary payment (key = the salary payment's own ID). A second attempt hits the constraint and is treated as "already done".
- A "pay cycle" is identified by the salary payment, not by user plus month (a user could legitimately receive two payments in a month). User plus month is used only for reminders and monthly summaries.
- Missed-run handling: if a salary payment exists with no execution (or an incomplete one) the next scheduler pass picks it up.

## Run Now (RECOMMENDED simplification)
- Applies only to confirmed salary payments that have no execution yet (for example, the automatic split was blocked by KYC or failed before starting), and never to funds already allocated or in transit.
- Shows the user a review of rules and expected allocations before confirming (PRD FR-18).
- Recorded as a manual execution, distinct from automatic, with its own reference, but it consumes the same salary payment, so the unique constraint prevents a second split of it.
