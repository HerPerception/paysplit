# Demo script (3 to 5 minutes)

Record the screen with your voice (Zoom, Teams, OBS or Windows Game Bar all work). Do a dry run first.

## Before you press record (5 minutes)
1. Open `https://paysplit-xrad.onrender.com/api/health/` so the free instance is awake.
2. Open the Swagger page `/api/docs/` in **two tabs**: one for the admin, one for the customer.
3. Log both in right before recording (`POST /api/auth/login`, then **Authorize** with the access token). Tokens last 15 minutes, so log in again if you take a break.
4. Make sure the customer has a wallet, a beneficiary, and rules. Easiest: do the setup once now and keep the same users, or do it live (slower).
5. Have a second terminal open in the project folder for the test run and one curl command. Run `Remove-Item Env:DATABASE_URL` first (PowerShell) so tests never touch the live database.
6. Close anything that shows secrets: Render environment page, Neon connection string, Paystack keys.

## What to show, with timings

| Time | Show | Say |
|---|---|---|
| 0:00 | README top and the live URL | "PaySplit is a backend API: it splits a salary into wallets and bank transfers by rules, with a double-entry ledger. It is deployed on Render with Neon Postgres." |
| 0:20 | `/api/docs/` | "This is the generated OpenAPI documentation. The web and mobile clients build against it." |
| 0:35 | Customer tab: `GET /api/wallets`, `GET /api/beneficiaries`, `GET /api/rules` | "The user has a savings wallet, a beneficiary and rules with priorities. Amounts are integers in kobo, percentages are basis points, so there is no floating-point money." |
| 1:00 | `POST /api/splits/simulate` with `{"salary_kobo": 60000000}` | "A preview: nothing moves, the engine shows what each rule would get and what stays in the salary account." |
| 1:30 | Admin tab: `POST /api/admin/pay-ins` | "Salary arrives. Paystack did not enable virtual accounts on my test business, so this is a simulated pay-in. It goes through the same signed webhook code a real salary would: signature check, duplicate protection, ledger credit, then the split." |
| 2:15 | Customer tab: `GET /api/executions` | "Savings got its money. The transfer to the beneficiary was refused by Paystack's sandbox because the test balance is empty. PaySplit marked it failed, returned the money and set the split to partially completed, with a plain-language reason." |
| 2:45 | `GET /api/transactions` and `GET /api/statements` (and `?format=csv`) | "Every movement is in the ledger: reserved, then released. The statement totals come from the same rows." |
| 3:15 | Admin tab: `GET /api/admin/reconciliation` | "Reconciliation checks that the ledger balances and that in-transit money matches unfinished transfers: healthy is true." |
| 3:30 | Terminal: forged webhook returns 401 (command below) | "A forged webhook is rejected and nothing is saved." |
| 3:50 | Terminal: `python manage.py test tests.test_transfers` | "These automated tests simulate the provider and cover timeouts, retries with the same reference, reversals and never paying twice. Concurrency tests on PostgreSQL deliver the same webhook six times at once and get one credit." |
| 4:20 | README "Honest status" | "What is not done: Dojah KYC is untested because the sandbox would not let me sign up, liveness is not built, and the Paystack transfer success path is covered by tests but not the live sandbox." |

Forged webhook command (PowerShell; `curl.exe` avoids the PowerShell alias):
```
curl.exe -i -X POST https://paysplit-xrad.onrender.com/api/webhooks/payments -H "Content-Type: application/json" -H "x-paystack-signature: forged" -d "{\"event\":\"charge.success\"}"
```
Expected: `HTTP/1.1 401`.

## Rules for yourself
- Say plainly what is simulated. Never claim a Paystack success or a Dojah check that did not happen.
- Do not show tokens, keys, the Neon string or the Render environment page.
- If something errors on camera, read the message aloud and move on. A calm handling of a failure is itself a demo of the product.
- Keep it under 5 minutes. Cut the statement or test run before cutting the honest-status section.
