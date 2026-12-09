# 05: Security, Access Control and KYC

## Authentication and authorization (DECIDED requirement, mechanism open)
- Authentication: who is calling. Authorization: what they may do. Both are required for user endpoints.
- Auth mechanism (token or session), password rules, email verification and password reset: see `06-open-decisions.md`. Whatever is chosen: hash passwords with the framework's strong hasher, short-lived access tokens, rate limit login, verification and password reset.
- Separate admin role. Customers cannot reach admin endpoints. Admin actions are audited.

## Object-level access (DECIDED, PRD FR-26)
- A user can only see or change their own Wallets, Beneficiaries, rules, salary account, transfers and transactions.
- **Implement once, centrally:** every query for these resources is scoped to the authenticated user through a shared base (shared queryset or manager and a shared permission class). Individual endpoints must not each remember to filter. Test with two users: user A requesting user B's resource gets not found (preferably not found rather than forbidden, to avoid leaking existence).

## Eligibility guard (DECIDED, PRD FR-06)
- One reusable guard that every money-moving action must pass: activate rule, Run Now, split execution, external transfer, Wallet movement. The check lives in the backend and cannot be bypassed by a direct API call.
- Money moves only when overall KYC status is **Approved** (statuses: not started, in progress, pending review, action required, approved, rejected, re-verification required).
- Allowed before approval: log in, view status, create or edit Wallets, Beneficiaries and **draft** rules.
- KYC approval does not bypass available-balance, transaction-limit or authorisation checks.
- Saved rules do not execute while eligibility is missing. A salary may still be credited, but the split waits (Run Now or the scheduler picks it up after approval).

## KYC provider (VERIFY choice)
- One real Nigerian sandbox (Dojah, Smile ID or Prembly): BVN or NIN, plus liveness where required.
- Behind a verification interface: start verification, get status, handle webhook. Map provider statuses to the internal set. KYC webhooks need the same signature check as payment webhooks.
- Mask sensitive identifiers in storage, responses and logs.
- Scope mentions tiered limits (verified vs unverified). RECOMMENDED minimum: unverified users cannot disburse at all; define one per-transfer and one daily limit for verified users in configuration.

## Other requirements (DECIDED, Scope sections 5 and 6)
- Input validation on every endpoint. Rate limiting on auth and sensitive endpoints.
- Secrets only in environment variables; none in the repo, client or logs. No sensitive data (bodies, signatures, ID numbers, full account numbers) in logs.
- Audit log: who did what and when for rule changes, disbursements, verification, logins, admin actions.
- Structured logging and a health check endpoint. Error tracking if time allows.
- Mask beneficiary account numbers in responses by default.
- Notifications: in-app plus the minimum emails listed in `00`. Avoid duplicate notifications for the same event (use the event reference as a key).
