# 02: Double-Entry Ledger

## Principles (DECIDED, PRD FR-27, Scope section 5)
- Every financial movement is recorded; every movement balances (debits equal credits).
- Ledger rows are immutable. No update, no delete. Reversals and corrections are new movements.
- Balances are derived by summing ledger lines. Never keep a mutable balance column as the source of truth. (A cached balance is allowed only if it is rebuildable and never used for decisions.)
- Amounts are integer kobo, currency explicit.

## Accounts (RECOMMENDED model)
- **User salary account:** holds the user's collected salary. One per user.
- **Wallet account:** one per Wallet.
- **In-transit account:** money committed to an external transfer but not yet confirmed.
- **External/provider account:** represents the outside world (employer pay-ins, money paid out via the provider). Money entering or leaving the system is the other side of this account.
Beneficiary bank accounts are not ledger accounts. We cannot know their balance. We only know what we sent.

## Movement and lines
A **movement** is one business event with a unique reference. It has two (or more) lines: one side debited, one side credited, equal totals. Fields (names indicative):
- unique reference (see scheme below), type, timestamp
- link to the originating salary payment and split execution (nullable where not applicable)
- link to the split rule (nullable)
- currency, and for each line: account, direction, amount in kobo
**Status does not live on ledger rows.** Status belongs on the transfer record (`03`). The ledger only records facts that already happened.

## Reference scheme (RECOMMENDED)
A movement reference is built from: originating salary event + rule (if any) + step. Steps:
- `credit`: salary arrives (External to Salary account). Reference uses the provider event ID. This is the one place where the provider event ID alone is the key.
- `allocate`: Salary account to Wallet (internal, immediate).
- `reserve`: Salary account to In-transit (beneficiary transfer decided).
- `settle`: In-transit to External (provider confirms success).
- `release`: In-transit to Salary account (provider confirms failure or reversal; money returns).
Unique constraint on the reference. A retry or crash that tries to write the same movement is rejected by the database and treated as "already done".

## Money story (use as the reference example)
1. Salary 600,000 arrives: External to Salary account (+600,000).
2. Mother's 100,000 decided: Salary account to In-transit.
3a. Provider confirms: In-transit to External. In-transit returns to zero.
3b. Provider fails: In-transit to Salary account (release). Original reserve row stays in history.
4. Unknown result (timeout): money stays in In-transit until the provider gives a definite answer. Do not release and do not settle.
Sum of all accounts is always zero.

## Rules for the agent
- Reserve (and, for wallets, allocate) and the creation of the pending transfer record happen in the **same database transaction** as the engine's decision. Provider calls happen after commit.
- Funds in In-transit are not available to other rules or to Run Now (PRD: committed funds must not be allocated twice).
- Provide a way to verify that all movements balance and that the derived balances match, for the reconciliation job and tests.
- Enforce immutability beyond application code if time allows (for example, database permissions or a trigger that blocks update and delete on ledger tables). If time does not allow, at least block it at the model and admin level and note this in the README.
