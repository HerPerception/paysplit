# Tool-choice writeup (DRAFT: rewrite each "why" in your own words and edit anything you disagree with)

The assessment grades the reasoning, so make sure you can defend every line below out loud.

| Choice | Why | Trade-off I accepted |
|---|---|---|
| **Python 3.12** | The language I am productive in under a short timebox. Native arbitrary-size integers suit kobo arithmetic, and `//` gives exact floor division for percentage rounding. | Slower than compiled languages, irrelevant at this scale. |
| **Django + Django REST Framework** | Built-in auth, ORM, migrations, permissions, validation and throttling save days. Database transactions, row locks (`select_for_update`) and constraints are first-class, and those carry the money-safety design. | Heavier than FastAPI/Flask. The ORM makes `save()` and admin edits easy, so I added an immutability layer for the ledger (model guard + Postgres trigger). |
| **drf-spectacular** | Generates the OpenAPI spec from the code, so the docs cannot drift from the API. | The schema needed annotations to be accurate. |
| **PostgreSQL (Neon free tier)** | Real transactions, row locking and strict unique constraints are the foundation of idempotency. SQLite has one writer, no row locks and may lose its file on free hosts. | Free tiers can sleep or have limits. |
| **Integer kobo + basis points** | No floating-point money; every calculation is exact and testable. | Clients must convert for display; field names end in `_kobo` to prevent mistakes. |
| **Double-entry, append-only ledger with an in-transit account** | Balances are derived, history is never rewritten, and uncertain transfers have an honest place to wait. | More rows and a derived-balance query instead of a simple balance column. |
| **Paystack (test mode)** | Nigerian provider with dedicated virtual accounts, transfers, bank-account resolution and signed webhooks in one sandbox. | Adapter not yet exercised against the live sandbox (stated in the README). Isolated behind a small interface so another provider can replace it. |
| **Dojah (sandbox)** | Nigerian BVN/NIN lookup. | Liveness not implemented; adapter not yet run against the sandbox. |
| **Provider ports + adapters** | The split engine, ledger and scheduler never import a provider SDK, which the Scope grades. Also lets tests use a strict fake provider. | A little more code than calling the SDK directly. |
| **Cron-called management command instead of Celery/Redis** | Recovery jobs are small, a few minutes of delay is acceptable, free hosts rarely give workers, and safety comes from database constraints rather than the scheduler. | Depends on an external cron; not suited to thousands of transfers per minute. |
| **JWT (simplejwt)** | Stateless tokens suit separate web and mobile clients. | Access tokens cannot be revoked before expiry (15 minutes). |
| **Render / Railway free tier** | Free, git-based deploys. | Free instances sleep; the first request after sleep is slow. |
| **Tests: Django test runner, a strict fake provider** | The fake rejects a repeated transfer reference like a real provider, so "never pay twice" is proven. Postgres-only tests prove DB-level immutability and real concurrency. | Fakes do not replace testing against the real sandbox. |
| **AI assistance** | State honestly which parts were generated with an AI assistant and how you reviewed them. | Reviewed code is still your responsibility in the interview. |
