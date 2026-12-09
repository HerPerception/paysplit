# PaySplit Backend

API and engine that route a user's incoming salary into wallets and bank transfers by user-defined rules, with a
double-entry ledger, safe retries and no double payments. Consumed by separate web and mobile clients.

* **Live API:** `<paste your deployed URL here>`   * **Docs (Swagger):** `<URL>/api/docs/`   * **OpenAPI file:** [`openapi.yaml`](openapi.yaml)
* **Stack:** Python 3.12, Django 5.2 + Django REST Framework, PostgreSQL (Neon/Supabase), Paystack (payments), Dojah (Nigeria KYC), drf-spectacular (OpenAPI). Reasons: [`docs/tool-choice.md`](docs/tool-choice.md)

## Honest status (read this first)

| Area | State |
|---|---|
| Split engine, ledger, webhooks, transfers, scheduler jobs, access control, API | **Built and tested.** 58 automated tests pass on SQLite and on PostgreSQL 16, including real concurrency tests and database-level ledger protection. |
| Paystack adapter (`payments/providers/paystack.py`) | **Written from the public docs, NOT yet run against the live Paystack sandbox.** Every endpoint/field marked `VERIFY` must be checked. Your first job after deploying. |
| Dojah KYC adapter (`kyc/providers/dojah.py`) | **Written from memory of the docs, NOT run against the sandbox.** Verify URLs, headers and response fields. |
| Paystack virtual accounts (salary pay-in) | Paystack enables Dedicated Virtual Accounts per business; a fresh test business may get "Dedicated NUBAN is not available for your business". Either ask Paystack support to enable it, or set `SIMULATE_SALARY_ACCOUNT_IF_UNAVAILABLE=true` (test keys only): PaySplit then creates a clearly labelled **simulated** salary account (`"simulated": true`) and the admin test pay-in drives the real webhook path. Say this honestly in your demo. Transfers to beneficiaries still use the real Paystack sandbox. |
| Liveness check | **Not implemented.** With `KYC_LIVENESS_REQUIRED=false` an identity match approves the user. Add a second step behind the same interface if you need it. |
| Cut for the timebox | PDF/CSV statements (JSON receipt exists), international KYC, MFA, user data export, Wallet-to-salary-account movement, most email types, push/SMS. |
| Deployment files (`render.yaml`, `Procfile`) | Not tested on a real host. |

The `fake` providers (`PAYMENT_PROVIDER=fake`, `KYC_PROVIDER=fake`) exist for tests and offline demos only. The assessment requires real sandbox integrations: switch to `paystack` / `dojah` before submitting.

## Run it locally (2 minutes, no accounts needed)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export DEBUG=true PAYMENT_PROVIDER=fake KYC_PROVIDER=fake CRON_SECRET=demo-cron
python manage.py migrate
python manage.py seed_demo          # creates admin@paysplit.test and ada@paysplit.test
python manage.py runserver
```
Open http://127.0.0.1:8000/api/docs/ . Walk through the flow with [`docs/curl-examples.md`](docs/curl-examples.md)
(register-free: it logs in as the seeded users). In fake KYC mode, BVN `11111111111` approves, `00000000000` rejects.

Run the tests: `python manage.py test` (add `DATABASE_URL=postgres://...` to also run the Postgres-only tests).

## Going real (Paystack + Dojah + Neon + a free host)

1. **Neon** (or Supabase): create a Postgres database, copy the connection string into `DATABASE_URL`.
2. **Paystack**: create a test-mode account, copy the **test secret key** into `PAYSTACK_SECRET_KEY`. In the dashboard: disable transfer OTP for test mode, and set the webhook URL to `https://<your-host>/api/webhooks/payments`. Check that your test account can create dedicated virtual accounts; if not, see "Pay-in without virtual accounts" below.
3. **Dojah** sandbox: set `DOJAH_APP_ID`, `DOJAH_SECRET_KEY`, `KYC_PROVIDER=dojah`.
4. **Deploy** (Render example in `render.yaml`): set the env vars from `.env.example`, `DEBUG=false`, a long random `SECRET_KEY`.
5. **Cron**: a free external cron (for example cron-job.org) calls `POST https://<host>/api/internal/run-recovery` every 5 minutes with header `X-Cron-Secret: <CRON_SECRET>`. This is the safety net, not the main trigger. Free hosts that sleep may delay it; that is acceptable by design.
6. Create an admin: `python manage.py createsuperuser`. For demos only, `ENABLE_ADMIN_KYC_OVERRIDE=true` lets an admin set a user's KYC status via `POST /api/admin/users/{id}/kyc-status`.

**Pay-in without virtual accounts.** The admin test pay-in (`POST /api/admin/pay-ins`) builds a signed provider-style event and
pushes it through the *same* webhook code a real salary uses (signature check, de-duplication, ledger credit, split). So the
whole flow can be demonstrated even if the sandbox cannot simulate a bank transfer. Say so honestly in your demo.

## How it works (approach)

```
Provider webhook ──► verify signature on raw bytes ──► ONE transaction: save event (unique) + credit ledger ──► 200
                                                                              │ after commit
                                         split engine (pure integer logic) ◄──┘
                                              │ ONE transaction: execution + items + ledger moves + transfer rows
                                              ▼
              wallets: salary ──► wallet (instant)        beneficiaries: salary ──► IN TRANSIT (reserved)
                                                                   │ sender calls provider with a stable reference
                                       provider webhook / status check ──► settle (transit ──► outside) or release (transit ──► salary)
   Cron (every few minutes): finish stuck splits · send due transfers · reconcile unknown ones · reminders
```

* **Money** is integer kobo everywhere. Percentages are basis points (1000 = 10%), rounded **down**; the dust stays in the
  salary account. A rule that cannot be paid in full is **skipped, never part-paid** (PRD FR-19).
* **Ledger** is double-entry and append-only: movements have signed lines that sum to zero; balances are derived by summing lines;
  Python blocks edits/deletes and, on PostgreSQL, a trigger blocks them in the database itself.
* **Never twice**: unique constraints on provider event, ledger movement reference, one split execution per salary payment, and one
  transfer per execution item; rows are locked while claimed; a transfer reuses the same provider reference on every retry.
* **Uncertain outcomes**: a timeout leaves the money *in transit*, shown to users as `pending`, never `failed`. Only a definite provider answer
  settles or releases it. A "not found" answer from the provider is the only thing that allows a re-send.
* **Access**: JWT auth; every user-owned query is scoped to the logged-in user in one shared mixin (`common/permissions.py`);
  one shared `KycApproved` guard protects every money-moving endpoint; admin endpoints require staff.

Full design decisions (with status DECIDED / RECOMMENDED / VERIFY): [`docs/specs/`](docs/specs/00-README-for-agent.md).

## Evidence for the hard parts (tests)

| Requirement | Test |
|---|---|
| Brief example, shortage, skip, rounding, tie-break | `tests/test_engine.py` |
| Balanced, immutable, idempotent ledger | `tests/test_ledger.py` |
| Bad/tampered signature saves nothing, duplicates create one credit, crash recovery, KYC-gated splitting | `tests/test_webhook_and_split.py` |
| Timeout, lost request, provider paid-but-we-never-heard, rejection, reversal, never double-pay | `tests/test_transfers.py` |
| Cross-user access, KYC guard, validation, history, dashboard, admin pay-in | `tests/test_api_access.py` |
| DB refuses UPDATE/DELETE on ledger; 6 simultaneous identical webhooks produce one credit and one split | `tests/test_postgres_only.py` |

## API overview

Full detail in Swagger (`/api/docs/`) and `openapi.yaml`. Amounts are `*_kobo` integers. Errors are `{"detail": "...", "code": "..."}`.

| Area | Endpoints |
|---|---|
| Auth | `POST /api/auth/register`, `/verify-email`, `/resend-verification`, `/login`, `/token/refresh`, `/password-reset/request`, `/password-reset/confirm` |
| Profile / KYC | `GET,PATCH /api/me`, `POST /api/kyc/start`, `GET /api/kyc/status` |
| Salary account | `POST /api/salary-account/provision`, `GET /api/salary-account` |
| Destinations | `/api/wallets`, `/api/beneficiaries`, `GET /api/banks` |
| Rules | `/api/rules` (create, list, patch, delete), `POST /api/splits/simulate` |
| Execution | `GET /api/executions`, `GET /api/splits/run-now/preview`, `POST /api/splits/run-now` |
| Money records | `GET /api/transactions` (filters: type, wallet_id, beneficiary_id, from, to, q), `/api/transactions/{ref}`, `/api/transactions/{ref}/receipt`, `GET /api/dashboard`, `GET /api/notifications` |
| Webhooks (public, signature-authenticated) | `POST /api/webhooks/payments`, `POST /api/webhooks/kyc` |
| Ops | `GET /api/health/`, `POST /api/internal/run-recovery` (secret header) |
| Admin (staff only) | `/api/admin/stats`, `/users`, `/users/{id}`, `/salary-payments`, `POST /pay-ins`, `/audit-log`, `/reconciliation` |

## Known limits and things to decide

* Any confirmed pay-in to a user's collection account counts as "salary" (the PRD leaves salary identification open).
* Rules cannot be checked against income at save time (the PRD stores an expected salary *date*, not an *amount*); over-allocation is handled at execution by skipping, and active percentage rules are capped at 100% in total.
* Throttling uses Django's in-process cache: with several server processes the limits apply per process. Use Redis for a shared limit.
* Webhook payloads are stored as received for reconciliation. They can contain customer details; restrict database access accordingly.
* No automatic currency conversion or fees: everything is NGN, provider fees are ignored.
