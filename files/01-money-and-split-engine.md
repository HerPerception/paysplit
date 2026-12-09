# 01: Money and the Split Engine

## Money (DECIDED)
- All amounts are integers in kobo (smallest unit). Store in a big-integer column. Currency is a separate explicit field (NGN).
- The API returns amounts in a form clients cannot corrupt. **RECOMMENDED:** integer kobo with a clearly named field such as `amount_kobo`. Never a JSON float.
- No float or decimal types in models, serializers or engine logic.

## Percentages (RECOMMENDED)
- Store a percentage as an integer in basis points (10% = 1000, 0.5% = 50). This keeps all arithmetic in integers.
- A percentage rule's requested amount = salary_kobo * basis_points divided by 10000, **rounded down** (integer floor division).

## Rule model (DECIDED, from PRD FR-14/15)
Each rule has: name, destination type (Wallet or Beneficiary), exactly one destination, allocation method (fixed or percentage), value, priority (1 highest to 10 lowest), status (draft, active, paused, deleted-soft).
- One rule per destination (unique constraint on destination).
- Percentage rules always use the **original confirmed salary amount** as the base. The base never shrinks after earlier rules run.

## Engine algorithm (DECIDED, from PRD FR-18/19)
Input: salary amount (kobo) and the user's rules. Pure logic, no database or provider calls inside it, so it can be unit-tested.
1. Consider only active rules. Sort by priority ascending, ties broken by earlier creation time.
2. `remaining` starts as the available salary amount.
3. For each rule in order:
   - Compute requested amount (fixed value, or percentage floor as above).
   - If requested <= remaining: allocate it. Reduce `remaining`.
   - Else: mark the rule **Skipped: Insufficient Funds**, recording requested and available (`remaining`). Do not allocate part of it. Continue to the next rule.
4. Whatever is left in `remaining` stays in the user's salary account. Nothing is moved automatically.
5. Output: a list of per-rule results (requested, allocated, status, reason) and the overall status.

## Rounding rule (DECIDED principle; method RECOMMENDED)
Round every requested amount down. The sum of allocations can therefore never exceed the available funds, and the rounding dust stays in the salary account with the rest of the remainder. The platform never keeps dust.

## Overall execution status (DECIDED, PRD FR-19)
- **Successful:** all applicable allocations succeeded.
- **Partially Completed:** at least one succeeded and at least one was skipped or failed.
- **Failed:** no allocation succeeded and the execution cannot complete.
- **Pending:** relevant transfers are awaiting confirmation.
Pending or failed allocations never count as successful allocations.

## Worked examples (use as tests)
1. Salary 600,000 NGN. Rules (priority order): savings fixed 200,000; mother fixed 100,000; brother fixed 50,000; a 10% rule (= 60,000). Total requested 410,000. All succeed. Remainder 190,000. Status Successful.
2. Salary 300,000 NGN. P1 mother 100,000; P2 savings 250,000; P3 brother 50,000. Mother paid (left 200,000). Savings skipped (needs 250,000, has 200,000). Brother paid (left 150,000). Status Partially Completed. Remainder 150,000.
3. Rounding: salary 100,001 kobo, 10% rule. Requested = floor(100001 * 1000 / 10000) = 10,000 kobo. Dust stays in the salary account.
4. Tie: two rules with priority 2. The earlier-created rule runs first.
(Compute all expected values in kobo in the tests.)

## Validation at rule save time (RECOMMENDED)
- Fixed values and percentages must be positive. Percentage must be at most 100%.
- Sum of active percentage rules must not exceed 100%.
- The PRD gives no expected salary **amount** (only the expected date), so fixed amounts cannot be checked against income at save time. Over-allocation is handled at execution by skipping. The Scope says "rejects over-allocation": the 100% cap and execution-time protection are how this spec satisfies that. Confirm in `06-open-decisions.md`.
- Draft rules never execute. Active rules execute only when the user's KYC is Approved.
