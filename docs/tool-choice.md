# Tool choices for PaySplit (backend)

> Draft to put in `docs/tool-choice.md`. Edit every line so it is true for you and in your own words. Keep only reasons you can explain out loud in an interview, and delete or change anything that is not accurate.

## Summary of the architecture
A Django REST API on PostgreSQL. A signed provider webhook credits a double-entry ledger, a pure-integer split engine allocates the salary, wallet allocations are instant, and bank transfers are reserved in an "in transit" account and sent with a stable reference. A cron-called recovery command finishes anything left half-done. Providers (Paystack, Dojah) sit behind small interfaces so the engine, ledger and scheduler never import a provider SDK.

## Languages, frameworks and libraries
| Choice | Why I chose it | Trade-off I accepted |
|---|---|---|
| **Python 3.12** | The language I can build fastest in under a three-day limit. Integers have no size limit, which suits amounts in kobo. | Slower than compiled languages, which does not matter at this scale. |
| **Django + Django REST Framework** | Authentication, the ORM, migrations, permissions, validation and request throttling are built in. Database transactions, row locks and constraints are first-class, and my money-safety design depends on them. | Heavier than FastAPI or Flask. Django makes it easy to edit rows by accident, so I added an immutability guard for the ledger. |
| **drf-spectacular** | Generates the OpenAPI document from the code, so the documentation cannot drift from the API. | The generated schema needed a few annotations to be accurate. |
| **simplejwt (JWT)** | Stateless tokens suit separate web and mobile clients. Access tokens last 15 minutes. | A token cannot be revoked before it expires. |
| **gunicorn, whitenoise, dj-database-url** | Standard, small tools for running Django on a free host and reading the database address from the environment. | None worth noting. |

## Design decisions I made (and why)
* **Money as integer kobo, percentages as basis points.** The Scope forbids floating-point money. Integers make every calculation exact, and rounding down means the engine can never hand out more than it holds. I first thought of `Decimal`, then switched after reading the Scope.
* **Percentages come from the original salary, and priority decides the order.** This matches what a user expects from "10%", and it makes the result predictable and easy to explain.
* **A rule that cannot be paid in full is skipped, never part-paid.** A half-paid bill or rent can be worse than none. The skip is recorded with the requested and available amounts.
* **Leftover money (including rounding) stays in the user's salary account.** It is the user's money, and the platform never keeps it.
* **Double-entry ledger with an "in transit" account.** Balances are always calculated from ledger lines and never edited. Money committed to a transfer sits in transit until the provider gives a definite answer, so an uncertain result is never shown as a failure and a retry can never pay twice.
* **Database unique constraints, not "check then insert".** Duplicate webhooks, duplicate ledger movements, a second split of the same salary and a second transfer for the same instruction are all rejected by the database itself, so concurrent requests cannot slip through.

## Platforms and services
| Choice | Why | Trade-off |
|---|---|---|
| **PostgreSQL on Neon (free tier)** | Real transactions, row locking and strict constraints are the foundation of idempotency. SQLite allows one writer and its file would be lost on a free host. Neon's free database is separate from Render, so the ledger does not expire with the web service. | The database can pause when idle, so the first request can be slow. |
| **Render, free Web Service** | Free, deploys from git, gives an https URL. I chose a Web Service because the app only needs to answer HTTP requests (clients and the webhook). Background workers are not free on Render. | The free instance sleeps after about 15 minutes idle and takes about a minute to wake. |
| **cron-job.org (free external cron) calling a protected endpoint** | The recovery jobs are small and a few minutes' delay is acceptable. The database design makes a double run harmless, so I did not need Celery and Redis, which need extra paid services on Render. | It depends on an outside service. It would not suit thousands of transfers a minute. |
| **Paystack (test mode)** | Nigerian provider with bank lookup, transfers and signed webhooks in one sandbox. | My test business did not have virtual accounts enabled and had no test balance, so the salary arrival is simulated and no transfer succeeded in the live sandbox (see the README's honest status). |
| **Dojah** | Nigerian BVN and NIN lookup. | Its sandbox would not let me sign up, so the adapter is untested and KYC was approved by hand for the demo. Liveness is not built. |
| **Provider interfaces ("ports and adapters") and a strict fake provider for tests** | The core logic does not depend on any vendor, which the Scope grades. The fake refuses a repeated transfer reference like a real provider, so the tests can prove nothing is paid twice. | A little more code than calling an SDK directly. Fakes do not replace testing against the real sandbox. |
| **Django test runner, with PostgreSQL-only tests** | 64 tests cover the engine, ledger, webhook, transfers, access control and statements. The PostgreSQL-only tests prove the database refuses edits to ledger rows and that six simultaneous identical webhooks produce one credit. | The tests do not call Paystack or Dojah. |

## How I used AI assistance
[Edit this to match what you really did.] I used Claude, an AI assistant, as a design mentor and to generate most of the code, tests and documents from the PRD and Scope. I made the design decisions listed above, set up and configured Neon, Render and Paystack, debugged the live deployment (environment variables, database connection, token expiry, Paystack test accounts) and ran the demo. I can explain how the webhook, ledger, split engine and transfer flow work.

## What I would do with more time
* Run the Paystack integration against a funded test balance and enabled virtual accounts, and verify the live `transfer.success` webhook.
* Complete and verify the Dojah adapter, and add the liveness check.
* PDF statements, user data export, the monthly summary and login alert emails, and multi-factor authentication.
* Support Paystack's newer signed-webhook header, and use Redis for rate limits shared across several server processes.
