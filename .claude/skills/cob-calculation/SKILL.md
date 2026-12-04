---
name: cob-calculation
description: Implement or change deterministic insurance adjudication and Coordination of Benefits - deductibles, copayments, coinsurance, sublimits, sum insured, OPD restrictions, shared family limits, primary/secondary ordering, isolated scenario simulation and constrained out-of-pocket optimization - with Decimal arithmetic, financial invariants and independently derived golden tests. Use for any change that affects a monetary result.
---

# COB Calculation (deterministic domain engine)

Mathematical and compliance accuracy is 20% of the grade. This code lives in the `domain`
layer: pure, deterministic, no LLM, no I/O. Read `.claude/rules/insurance-compliance.md`
first.

## Trigger conditions
- Any change to adjudication, payer ordering, accumulators, limits or optimization.
- New policy condition type or new synthetic policy fixture.
- A discrepancy between outputs (letter, Sankey, audio) and the engine.

## Required inputs
- Policy configurations (Pydantic) with clause IDs and assumption IDs.
- Claim/bill line items (Decimal amounts, category e.g. OPD/IPD, service date).
- Accumulator state per policy/member/family (deductible met, limits used).
- COB rule configuration: ordering rule (`employee_first` mock rule vs
  `patient_selectable`) and secondary method (see below).

## Procedure
1. **Eligibility per line:** apply exclusions, waiting periods, category restrictions
   (e.g. OPD not covered or capped) -> `eligible` and `ineligible` with reason codes.
2. **Payer order:** determine primary/secondary from configured rule; record the rule and
   reason. Patient-selectable ordering is only allowed when every policy permits it.
3. **Primary adjudication**, in configured order (default, documented as an assumption):
   deductible (remaining for the year) -> copayment -> coinsurance -> sublimit ->
   remaining sum insured / shared family limit. Each step is a traced `RuleStep`
   (clause ID, input, output).
4. **Secondary adjudication** on the **remaining balance** using the configured method:
   - `standard`: pay `min(own_benefit, remaining_balance)`.
   - `non_duplication`: pay `max(0, own_benefit - primary_paid)`, capped at remaining.
   - Own deductible applies to its own accumulator; no deductible credit transfer unless
     a clause explicitly allows it.
5. **Accumulators:** produce new accumulator state as output (immutable inputs). Only
   `actual` claims commit accumulators; `projected` claims run on copies.
6. **Scenarios:** simulate alternatives (payer orders, timing, projected future claims) on
   isolated deep copies; never mutate committed state.
7. **Optimization:** enumerate permissible alternatives (small search space; brute force
   is fine), minimise patient out-of-pocket subject to constraints (rules, limits,
   preserving limits for projected claims if requested). Deterministic tie-break rule.
   Output compared alternatives and constraints, never "guaranteed" savings.
8. **Invariant check** before returning; violations raise `InvariantViolation`.

## Invariants (assert in code and property tests)
- `billed == sum(insurer_paid) + patient_responsibility` (exact Decimal equality).
- `0 <= insurer_paid[i] <= own_benefit[i]`; `sum(insurer_paid) <= eligible`.
- No reimbursement beyond actual expense across policies (indemnity).
- Limits and sum insured never exceeded; accumulators monotonic for actual claims.
- Excluded lines have zero insurer payment.

## Golden case example (synthetic; derive by hand, document in fixture)
Bill 10,000.00 eligible. Primary A: deductible 500.00, coinsurance 20%.
A pays (10,000.00 - 500.00) x 0.80 = 7,600.00; remaining 2,400.00.
Secondary B: deductible 1,000.00, coinsurance 10%; own benefit on full bill
(10,000.00 - 1,000.00) x 0.90 = 8,100.00.
`standard`: B pays min(8,100.00, 2,400.00) = 2,400.00, patient 0.00.
`non_duplication`: B pays 8,100.00 - 7,600.00 = 500.00, patient 1,900.00.
Conservation holds in both: 7,600 + 2,400 + 0 = 7,600 + 500 + 1,900 = 10,000.

## Validation criteria
- Golden tests with hand-derived expectations (derivation in a comment or fixture field),
  covering: deductible partially met, exhausted sublimit, OPD exclusion, shared family
  limit hit, both COB methods, both ordering rules, zero bill, rounding boundary.
- Hypothesis property tests for all invariants.
- Mutation sensitivity: swapping step order or changing a rate changes asserted values.

## Expected outputs
- Domain functions/models with type hints and Decimal only.
- `AdjudicationResult` (canonical result) with per-line, per-payer breakdown, rule trace
  and assumption IDs - the single source for all output modalities.
- Tests in `tests/unit/cob/` and `tests/property/`; assumptions in `docs/ASSUMPTIONS.md`.
