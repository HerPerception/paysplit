# 03: Webhooks, Transfers, Idempotency and Reconciliation

## Webhook receiver for pay-in (DECIDED design, VERIFY provider details)
Order of operations, in this exact order:
1. Read the **raw request body bytes**. Verify the signature before parsing or using any data. VERIFY in Paystack docs: header `x-paystack-signature`, HMAC SHA512 of the raw body using the secret key. Compare in constant time.
2. If verification fails: return **401**, save nothing, log one short line (time, source IP, "bad signature"). Never log the body, signature value or secrets.
3. Verified: in **one database transaction**, insert the event record (unique on provider plus provider event ID) and write the salary credit movement. Identify the user from the virtual account the funds arrived in.
4. If the event record already exists (duplicate delivery): do nothing and return **200**.
5. Return **200** after commit. 200 means "received safely, stop retrying", not "everything succeeded".
6. Start the split after commit. If this fails or the process dies, the recovery job finishes it (`04`).
- RECOMMENDED: before crediting, confirm the transaction with the provider's verify endpoint (VERIFY availability) and compare amount and account.
- Handle out-of-order and repeated events: a final status (success, failed, reversed) must not be overwritten by an older or duplicate event.
- Salary identification: PRD leaves open how to tell salary from other credits. RECOMMENDED for the timebox: treat any confirmed pay-in to the collection account as a salary payment, and record the decision in the README.

## Transfer record (separate from the ledger)
One record per external transfer instruction: id, user, split execution, rule, beneficiary, amount, **unique idempotency reference**, provider reference, status, attempt count, timestamps.
- Statuses: pending, success, failed, retrying (Scope), plus an explicit **unknown/in-flight** state RECOMMENDED for timeouts (PRD: an uncertain result is never shown as a definitive failure).
- Status changes happen here only. Ledger rows are never edited.
- Record every attempt and its outcome.

## Sending a transfer
1. In the engine's transaction: reserve the money (`02`) and create the transfer record with its unique reference. Commit.
2. After commit, a sender calls the provider using that same reference. VERIFY Paystack's transfer reference rules (format, length, uniqueness) and recipient creation flow.
3. Final result arrives by provider webhook (success, failed, reversed) and/or status check by reference. On success: settle. On definite failure: release.

## Timeouts and unknown outcomes (DECIDED, PRD FR-28)
- Never retry blindly. First mark unknown and keep funds in In-transit.
- Ask the provider for the status of that reference.
- Retry only if the provider says the transfer does not exist, and retry with the **same reference**.
- The provider's own duplicate-reference rejection is a second safety net, not the primary one. Our unique reference and state check are the primary protection.

## Reconciliation (Scope section 5)
- A job compares our transfer records and in-transit balances with the provider's records and reports mismatches (missing, stuck, status differences, amount differences).
- Mismatches are surfaced (admin endpoint and log), not silently fixed. Where provider truth is unambiguous, apply it by adding new ledger movements.
- Receipts and statements must agree with ledger records.
