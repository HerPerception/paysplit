# 06: Open Decisions and Assumptions

Mark each item as the engineer confirms or changes it. The agent must not silently pick.

## Needs the engineer's decision
1. **Auth mechanism:** token-based (for web and mobile clients) or session-based? Email verification method (link or code)?
2. **KYC provider:** which Nigerian sandbox (Dojah, Smile ID, Prembly), and is liveness available in its free sandbox?
3. **Payments provider:** Paystack confirmed? Check that its sandbox supports dedicated virtual accounts for pay-in and the transfer flow needed. If virtual accounts are not available in test mode, the admin pay-in flow must simulate the provider event through the real webhook path (the PRD, FR-32, requires the pay-in to exercise the provider event flow).
4. **Free host and cron:** which host (Render, Railway, other), and which free external cron calls the recovery commands? Check current free-tier limits (sleep behaviour, cron support).
5. **Time budget:** exact deadline and real working hours left, so the cut list can be adjusted.

## Assumptions recommended in these specs (confirm or override)
- Percentages stored as basis points; amounts floor-rounded; dust stays in the salary account.
- Any confirmed pay-in to the collection account counts as a salary payment (PRD leaves salary identification open).
- Run Now only applies to salary payments with no execution yet.
- Save-time validation: percentages sum to at most 100%; fixed-vs-income checked only at execution (no expected salary amount in the PRD).
- Extra transfer state "unknown/in-flight" for timeouts.
- Ledger immutability: at least model-level, database-level if time allows.
- Limits and fees: define one per-transfer and one daily limit in configuration; fees ignored unless the provider charges them in the sandbox (the PRD says fees are an open decision).

## Provider facts to verify in current docs
- Signature header name and algorithm for webhooks.
- Transfer reference format and duplicate-reference behaviour.
- Account name lookup (resolve) endpoint for beneficiary creation.
- Which webhook events exist for pay-in and for transfer success, failure and reversal.
- Whether a verify-by-reference endpoint exists for both pay-ins and transfers.
