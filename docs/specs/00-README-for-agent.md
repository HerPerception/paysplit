# PaySplit Backend: Agent Brief

Read this file first, then the numbered specs in order. These specs are design decisions, not code. Implement them; do not redesign them. If a spec is silent or contradicts another, stop and list the question in `06-open-decisions.md` instead of guessing.

## Status legend
- **DECIDED**: the engineer chose this, or the PRD/Scope mandates it. Do not change.
- **RECOMMENDED**: proposed during design discussion, not yet explicitly confirmed. Follow unless the engineer overrides.
- **VERIFY**: a provider detail to confirm in current official docs before relying on it.

## Product in one paragraph
PaySplit receives a user's salary into a dedicated collection (virtual) account, then automatically splits it by user-defined rules into internal Wallets and external Beneficiary transfers. The remainder stays in the salary account. Every movement is recorded in an immutable double-entry ledger. This project is the backend API and engine only. Web and mobile clients are separate.

## Stack
- **DECIDED:** Python, Django (with Django REST Framework), OpenAPI generated from code (drf-spectacular is the usual package; VERIFY it fits the installed versions).
- **RECOMMENDED:** PostgreSQL on Neon or Supabase (free tier). Reason: real transactions, row locking, strict unique constraints, durable storage. Do not use SQLite.
- **RECOMMENDED:** No Celery/Redis. Recovery jobs are Django management commands called by a free external cron. See `04-scheduler-and-pay-cycles.md`.
- **VERIFY:** Payments sandbox: Paystack (Nigeria). KYC sandbox: one Nigerian provider (Dojah, Smile ID or Prembly). Email: one free email sandbox.

## Architecture rules (non-negotiable)
1. **Money is integer kobo.** No floats and no decimals anywhere in the engine, models or API. Currency is always explicit (NGN).
2. **The ledger is append-only.** Never update or delete ledger rows. Corrections are new rows. Balances are computed from the ledger, never stored and edited.
3. **Provider code is isolated behind two small interfaces** (a payments port and a verification port). The split engine, ledger and scheduler must not import any provider SDK or call a provider directly. Adapters map provider responses to the internal status sets.
4. **Every operation that can be repeated has a unique reference enforced by a database unique constraint.** Do not rely on "check then insert" in application code.
5. **Anything that moves money or changes a balance runs in one database transaction.** Calls to external providers happen outside the transaction, after commit.
6. **Secrets live in environment variables.** Never in the repo, responses or logs.

## In scope (build)
Auth, KYC (one real Nigerian sandbox), salary account (virtual account via provider), wallets, beneficiaries (with account lookup), split rules, split engine, automatic split on confirmed salary, Run Now, double-entry ledger, transfers with idempotency, webhooks with signature check, reconciliation job, transaction history (paginated, filterable), dashboard summary endpoint, notifications (in-app plus the minimum emails), audit log, admin endpoints (users, salary transactions, test pay-in), OpenAPI, README, deployment, Postman collection or curl examples.

## Cut for the timebox (state honestly in the README as "not done")
PDF/CSV statements and rich receipts (a JSON receipt endpoint is enough), international KYC, MFA, user data export, Wallet-to-salary-account movement (PRD marks it "should have"), most email types (keep: verification result, receipt per successful disbursement, failed-transfer alert if time allows), push/SMS.

## Build order
1. Deploy an empty Django project with Postgres connected. Sign up for all sandboxes early.
2. Models and constraints (`02-ledger.md`).
3. Split engine as pure logic with tests (`01-money-and-split-engine.md`).
4. Webhook receiver and ledger credit (`03-webhooks-and-transfers.md`).
5. Transfers, reservation, settlement and failure paths.
6. Auth, access scoping, KYC adapter and guard (`05-security-access-kyc.md`).
7. Recovery commands (`04-scheduler-and-pay-cycles.md`).
8. Admin endpoints, dashboard, history, notifications.
9. Last, protected time: OpenAPI, README, tool-choice writeup, demo.

## Required tests (minimum)
- Split engine: the examples in `01`, including shortage, skip, rounding and tie-breaking.
- Webhook: bad signature rejected and nothing saved; duplicate delivery creates one credit; crash-between-steps recovery.
- Ledger: every movement balances; duplicate reference rejected; balances derived correctly.
- Transfers: timeout leaves money in transit; retry reuses the same reference; no double payment.
- Access: user A cannot read or change user B's data; unapproved KYC cannot move money.

## Deliverables checklist (from the brief)
Public repo with README (setup, run, approach), live API URL on a free host, OpenAPI spec plus Postman or curl examples, 3 to 5 minute demo, tool-choice writeup (required: each tool, sandbox, platform, language and framework, with the reason).
