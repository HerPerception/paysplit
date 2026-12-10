# PaySplit Backend

API and engine that route a user's incoming salary into wallets and bank transfers by user-defined rules, with a
double-entry ledger, safe retries and no double payments. Consumed by separate web and mobile clients.

* **Live API:** https://paysplit-xrad.onrender.com   * **Swagger docs:** https://paysplit-xrad.onrender.com/api/docs/   * **Health check:** https://paysplit-xrad.onrender.com/api/health/
* **OpenAPI file:** [`openapi.yaml`](openapi.yaml)   * **curl examples:** [`docs/curl-examples.md`](docs/curl-examples.md)   * **Demo script:** [`docs/demo-script.md`](docs/demo-script.md)
* **Stack:** Python 3.12, Django 5.2 + Django REST Framework, PostgreSQL on Neon, Paystack sandbox (payments), Dojah (Nigeria KYC, not yet verified), drf-spectacular (OpenAPI), deployed on Render (free web service). Reasons: [`docs/tool-choice.md`](docs/tool-choice.md)
* **Demo video:** https://streamable.com/311p3a
> The live API runs on a free Render instance that sleeps after about 15 minutes without traffic. The first request after a quiet spell can take about a minute. Open `/api/health/` first.

## Honest status (read this first)

### Verified working on the live deployment
Exercised by hand against https://paysplit-xrad.onrender.com with a real Paystack **test** key and a Neon database:

* Admin and customer login (JWT), Swagger UI, health check.
* `GET /api/banks` returns Paystack's bank list (the secret key and the connection to Paystack work from Render).
* Creating a beneficiary calls Paystack's account lookup. Paystack's test mode only accepts its documented test account (Zenith Bank, code `057`, account `1000000001`), which resolved successfully.
* Creating a wallet, rules (fixed amounts, priorities), the split simulation, and an **admin test pay-in** that split the salary, followed by the dashboard, executions and reconciliation views.
* Database migrations ran on Neon, and the Render service reads `DATABASE_URL` from its environment.
* The recovery job is called by cron-job.org (`POST /api/internal/run-recovery` every 5 minutes with the `X-Cron-Secret` header). Two scheduled runs returned 200. The first manual call failed with an HTML error page from Render while the free instance was waking after a deploy, and succeeded once it was awake. The jobs are idempotent, so a missed or repeated run is harmless.

### Verified by automated tests (run locally, not on Render)
64 tests pass on SQLite and on PostgreSQL 16, including real concurrency tests (six identical webhooks delivered at the same instant produce one credit and one split) and a test that the **database itself** refuses UPDATE/DELETE on ledger rows. The statement endpoint (JSON and CSV, with spreadsheet-formula protection) and the plain-language transfer failure reason are covered by these tests. The three PostgreSQL-only tests are skipped on SQLite.

### Not verified, simulated or not done
| Area | State |
|---|---|
| Paystack virtual (salary) account | Paystack answered "Dedicated NUBAN is not available for your business" for this test business. The deployment runs with `SIMULATE_SALARY_ACCOUNT_IF_UNAVAILABLE=true`, so the salary account is a clearly labelled **simulated** account (`"simulated": true`, account number starts with `99`). It only works with a `sk_test_` key. |
| Salary arrival | Driven by the admin test pay-in, which builds a signed provider-style event and runs it through the **same** webhook code a real salary uses (signature check, duplicate protection, ledger credit, split). No real bank transfer was made into a virtual account. |
| Beneficiary transfer to the Paystack sandbox | A transfer was attempted against the Paystack sandbox and refused with "Your balance is not enough to fulfil this request" (the test business has no test balance). PaySplit marked the transfer `failed`, returned the reserved funds to the salary account and set the split to `partially_completed`. No `transfer.success` webhook was received because no transfer succeeded. The successful-transfer path is covered by automated tests that use a fake provider; it has **not** been verified against the live sandbox. |
| Paystack webhook delivery | The webhook URL is configured in the Paystack test dashboard. No real Paystack event has reached the app yet, because the salary pay-in was simulated and no transfer succeeded. Signature checking and duplicate handling are covered by automated tests. |
| Dojah KYC adapter (`kyc/providers/dojah.py`) | **Not run against the sandbox.** The Dojah sandbox would not let me start (I could not complete its onboarding), so for the demo the customer's KYC status was set to `approved` by hand in the Django admin (`/django-admin/`). The adapter was written from memory of Dojah's docs and every URL and field needs checking. |
| Liveness check | **Not implemented.** With `KYC_LIVENESS_REQUIRED=false` an identity match would approve the user. |
| Cut for the timebox | PDF statements (CSV and JSON statements and a JSON receipt exist), international KYC, MFA, user data export, Wallet-to-salary-account movement, the monthly split summary and login-alert emails (other emails print to the server log unless an email provider is configured), push/SMS. |
| `render.yaml` | Not used. The service was configured by hand in the Render dashboard (build and start commands below). |

The `fake` providers (`PAYMENT_PROVIDER=fake`, `KYC_PROVIDER=fake`) exist for tests and offline demos only. The live deployment uses `PAYMENT_PROVIDER=paystack`.

## Try the live API

1. Open `/api/health/` (should show `{"status":"ok"}`), then `/api/docs/`.
2. `POST /api/auth/login` with an account's email and password, copy the `access` value, click **Authorize** and paste it (token only, no quotes). Access tokens last 15 minutes, so log in again if you see `token_not_valid`.
3. Follow the flow in [`docs/curl-examples.md`](docs/curl-examples.md): KYC, salary account, wallet, beneficiary, rules, `POST /api/splits/simulate`, admin `POST /api/admin/pay-ins`, then `GET /api/dashboard` and `GET /api/admin/reconciliation`.

Money values are integers in kobo: 200,000 naira is `20000000`. Percentages are basis points: `1000` is 10%.

## Run it locally (2 minutes, no accounts needed)

macOS / Linux:
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export DEBUG=true PAYMENT_PROVIDER=fake KYC_PROVIDER=fake CRON_SECRET=demo-cron
python manage.py migrate
python manage.py seed_demo          # creates admin@paysplit.test and ada@paysplit.test
python manage.py runserver
```

Windows PowerShell (set the variables one per line, then run the same `migrate`, `seed_demo` and `runserver` commands):
```powershell
python -m venv .venv ; .venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:DEBUG="true"
$env:PAYMENT_PROVIDER="fake"
$env:KYC_PROVIDER="fake"
$env:CRON_SECRET="demo-cron"
```

Open http://127.0.0.1:8000/api/docs/. In fake KYC mode, BVN `11111111111` approves and `00000000000` rejects.

Run the tests: `python manage.py test` (add `DATABASE_URL=postgres://...` to also run the Postgres-only tests).

## Deploying (what was actually done)

1. **Neon** Postgres: copy the direct (non-pooled) connection string, ending in `?sslmode=require`, into `DATABASE_URL`.
2. **Render** web service, free plan:
   * Build command: `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate`
   * Start command: `gunicorn paysplit.wsgi --workers 2 --timeout 60`
   * Environment: see [`.env.example`](.env.example). Required: `SECRET_KEY`, `DEBUG=false`, `DATABASE_URL`, `PAYSTACK_SECRET_KEY` (a **test** key), `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `CRON_SECRET`.
   * Sandbox-only: `SIMULATE_SALARY_ACCOUNT_IF_UNAVAILABLE=true` (see the table above).
3. **Paystack** dashboard (test mode): webhook URL `https://paysplit-xrad.onrender.com/api/webhooks/payments`, transfer OTP disabled, and the IP whitelist left empty (Render's free tier has no fixed outbound IP). Do not enable the newer webhook signing secret: this version verifies the `x-paystack-signature` header only.
4. **Cron**: a free external cron calls `POST /api/internal/run-recovery` every 5 minutes with header `X-Cron-Secret: <CRON_SECRET>`. It is the safety net, not the main trigger.
5. **Admin account**: created with `python manage.py createsuperuser` against the Neon database. `ENABLE_ADMIN_KYC_OVERRIDE=true` lets an admin set a user's KYC status through the API for demos; keep it off otherwise.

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
| Cross-user access, KYC guard, validation, history, dashboard, admin pay-in, simulated salary account safety, statements (JSON and CSV), friendly failure reasons | `tests/test_api_access.py` |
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
| Money records | `GET /api/transactions` (filters: type, wallet_id, beneficiary_id, from, to, q), `/api/transactions/{ref}`, `/api/transactions/{ref}/receipt`, `GET /api/statements` (JSON with totals; add `?format=csv` to download), `GET /api/dashboard`, `GET /api/notifications` |
| Webhooks (public, signature-authenticated) | `POST /api/webhooks/payments`, `POST /api/webhooks/kyc` |
| Ops | `GET /api/health/`, `POST /api/internal/run-recovery` (secret header) |
| Admin (staff only) | `/api/admin/stats`, `/users`, `/users/{id}`, `/salary-payments`, `POST /pay-ins`, `/audit-log`, `/reconciliation` |

## Known limits and things to decide

* Any confirmed pay-in to a user's collection account counts as "salary" (the PRD leaves salary identification open).
* Rules cannot be checked against income at save time (the PRD stores an expected salary *date*, not an *amount*); over-allocation is handled at execution by skipping, and active percentage rules are capped at 100% in total.
* Paystack's newer `Paystack-Signature` header (with a `whsec_` signing secret) is not supported yet; only the older `x-paystack-signature` is verified.
* Throttling uses Django's in-process cache: with several server processes the limits apply per process. Use Redis for a shared limit.
* Webhook payloads are stored as received for reconciliation. They can contain customer details; restrict database access accordingly.
* Users see a plain-language transfer failure reason (`transfer_message` on execution items), never the provider's raw error text. The raw text is kept in the database for the operator.
* No currency conversion or fees: everything is NGN, provider fees are ignored.
* Free-tier hosting sleeps when idle, and the free web service's filesystem is wiped on restart. PaySplit keeps no state on disk; all state is in Neon.
