# Household Coordination of Benefits Summary

> **PROVISIONAL - open review items remain; figures may change after human review.**

> All payments are estimates from synthetic policy terms, not guarantees of insurer approval or payment. Nothing has been submitted to any insurer.

Scenario shown: **Best permitted order (policyholder choice)**. Total expenses of INR 4,80,000 are projected to be shared as follows: the insurers pay Plan A INR 1,03,500, Plan B INR 3,50,000, and the household pays INR 26,500.

## At a glance

| Measure | Amount / status | Note |
|---|---|---|
| Total expenses | INR 4,80,000 | Provisional estimate: completed and planned care for the household. |
| Plan A projected payment | INR 1,03,500 | Provisional estimate from Insurer1 (synthetic). Includes planned-procedure estimates. |
| Plan B projected payment | INR 3,50,000 | Provisional estimate from Insurer2 (synthetic). Includes planned-procedure estimates. |
| Patient out-of-pocket | INR 26,500 | Provisional estimate: household share across all claims (Best permitted order (policyholder choice)). |
| Potential savings | INR 3,100 | Lower out-of-pocket than the employee-first baseline; requires the policyholder's confirmation of payer order (A-004). |
| Authorization status | Required - not yet requested | Pre-authorisation is required by Plan A and Plan B for planned care. Draft requests are prepared for provider review; nothing has been submitted and approval is not guaranteed. Completed care is claimed as reimbursement with supporting documents. |

## Who pays what, per claim

| Claim | Patient | Type | Billed | Insurer payments (in payer order) | Patient pays |
|---|---|---|---|---|---|
| Completed services invoice SYN-PT-2026-0412: Physical therapy evaluation, Therapeutic exercise session | Priya Sen | Completed care | INR 30,000 | Plan B (Insurer2 (synthetic)) (primary): INR 16,000; Plan A (Insurer1 (synthetic)) (secondary): INR 8,100 | INR 5,900 |
| Planned procedure estimate SYN-EST-2026-1187: Arthroscopic ACL reconstruction, Arthroscopic meniscectomy | Aarav Sen | Planned (estimate) | INR 4,50,000 | Plan B (Insurer2 (synthetic)) (primary): INR 3,34,000; Plan A (Insurer1 (synthetic)) (secondary): INR 95,400 | INR 20,600 |

Payer order and the rule that decided it:

- **Priya Sen**: Plan B then Plan A. Policyholder choice (A-004), pending the policyholder's confirmation: this order gives the lowest projected household out-of-pocket among the permitted orders. Under the employee-first mock rule (A-003), Plan A would pay first.
- **Aarav Sen**: Plan B then Plan A. Employee-first order (A-003), which is also the lowest projected household out-of-pocket order among the permitted alternatives; the policyholder's confirmation is still requested (A-004).

## Scenario comparison

| Scenario | Payer order | Plan A (Insurer1 (synthetic)) | Plan B (Insurer2 (synthetic)) | Household pays | vs baseline |
|---|---|---|---|---|---|
| Employee-first baseline | Priya Sen: Plan A then Plan B; Aarav Sen: Plan B then Plan A | INR 1,06,400 | INR 3,44,000 | INR 29,600 | INR 0 |
| Best permitted order (policyholder choice) | Priya Sen: Plan B then Plan A; Aarav Sen: Plan B then Plan A | INR 1,03,500 | INR 3,50,000 | INR 26,500 | -INR 3,100 |
| Alternative permitted order 1 | Priya Sen: Plan B then Plan A; Aarav Sen: Plan A then Plan B | INR 3,00,000 | INR 1,26,480 | INR 53,520 | +INR 23,920 |
| Alternative permitted order 2 | Priya Sen: Plan A then Plan B; Aarav Sen: Plan A then Plan B | INR 3,00,000 | INR 1,20,000 | INR 60,000 | +INR 30,400 |

Constraints on the comparison:

- Employee-first order is the assessment's mock default (A-003).
- Alternative orders require every covering policy to permit policyholder choice and the policyholder's confirmation (A-004).
- Claims are coordinated in treatment chronology: completed services before planned ones, sharing family sum insured and deductible balances.
- Projected payments for planned procedures depend on pre-authorisation approval and are estimates, not guarantees of insurer approval.
- Tie-break: lowest household out-of-pocket, then fewest departures from employee-first, then policy-id order.

## Next steps

1. Submit Priya Sen's reimbursement claim for completed care to Plan B first, then to Plan A with the primary settlement statement.
2. Confirm the policyholder's choice of Plan B as primary payer for Priya Sen (A-004); otherwise the employee-first order applies.
3. Ask the treating provider to review, complete and sign the draft pre-authorisation letters for Aarav Sen to Plan A and Plan B before the planned procedure; approval is not guaranteed.
4. Resolve review item: Document priya-pt-invoice: extracted values need confirmation (extraction_recovered, value_corrected).
5. Resolve review item: code_requires_review: Inferred candidate CPT 97161 for line 1 ('Physical therapy evaluation') requires confirmation
6. Resolve review item: code_requires_review: Inferred candidate CPT 97110 for line 2 ('Therapeutic exercise session') requires confirmation
7. Resolve review item: code_requires_review: Inferred candidate CPT 97110 for line 3 ('Therapeutic exercise session') requires confirmation
8. Resolve review item: missing_clinical_information: Laterality of the knee injury is not documented for Aarav Sen
9. Resolve review item: claim-priya-pt-invoice: line 1 procedure code 97161 is an inferred candidate; line 2 amount was inferred and needs review; line 2 procedure code 97110 is an inferred candidate; line 3 procedure code 97110 is an inferred candidate
10. Resolve review item: The recommended payer order differs from the employee-first default and needs the policyholder's confirmation and each insurer's acceptance.

## Open questions and uncertainties

- Document priya-pt-invoice: extracted values need confirmation (extraction_recovered, value_corrected).
- code_requires_review: Inferred candidate CPT 97161 for line 1 ('Physical therapy evaluation') requires confirmation
- code_requires_review: Inferred candidate CPT 97110 for line 2 ('Therapeutic exercise session') requires confirmation
- code_requires_review: Inferred candidate CPT 97110 for line 3 ('Therapeutic exercise session') requires confirmation
- missing_clinical_information: Laterality of the knee injury is not documented for Aarav Sen
- claim-priya-pt-invoice: line 1 procedure code 97161 is an inferred candidate; line 2 amount was inferred and needs review; line 2 procedure code 97110 is an inferred candidate; line 3 procedure code 97110 is an inferred candidate
- The recommended payer order differs from the employee-first default and needs the policyholder's confirmation and each insurer's acceptance.
- Priya Sen: line 1 procedure code 97161 is an inferred candidate
- Priya Sen: line 2 amount was inferred and needs review
- Priya Sen: line 2 procedure code 97110 is an inferred candidate
- Priya Sen: line 3 procedure code 97110 is an inferred candidate
- Laterality of the knee injury is not documented for Aarav Sen
- Evaluation complexity (history, examination, clinical presentation and decision making) is not documented, so 97161/97162/97163 cannot be distinguished.
- Treatment minutes per session are not documented; billable 15-minute units cannot be derived from the session count.
- Injury date/acuity is not documented; WHO ICD-10 separates current tears (S83.-) from old tears (M23.-).
- Laterality (left/right) is not stated in the source documents.
- WHO ICD-10 classifies meniscus injury combined with cruciate ligament injury to S83.7; a coder must confirm whether S83.7 or separate S83.2/S83.5 codes apply.
- The back region is not documented; a more specific M54.x category (e.g. M54.5 low back pain) needs the region.
- Planned-procedure payments are projections that depend on pre-authorisation review; they are estimates, not guarantees of insurer approval.

## Assumptions

- **A-001**: All people, policies, providers and documents are synthetic.
- **A-003**: Employee-first payer order is a mock assessment rule, not a regulation.
- **A-004**: Other payer orders need every policy to permit choice and the policyholder's confirmation.
- **A-005**: Cost sharing per line: exclusion, deductible, copayment, coinsurance, then OPD sublimit, procedure limit and family sum insured.
- **A-008**: Insurer benefit is rounded to the paisa (half-up) once per line, after coinsurance.
- **A-012**: CPT numbers are mock insurer billing identifiers.
- **A-013**: Diagnoses use WHO ICD-10 (2019) categories; laterality is never assumed.
- **A-016**: Policy balances are the brief's synthetic remaining amounts.
- **A-017**: A secondary payer applies its own remaining deductible and coinsurance to the unpaid balance.
- **A-018**: Deductibles are per member and policy; sum insured and OPD sublimit are shared by the family.
- **A-019**: The planned surgery is assumed to fall in the current policy year.
- **A-020**: Completed physiotherapy is outpatient (OPD); the surgery is inpatient/day-care.
- **A-021**: Completed care is coordinated before planned care; nothing is submitted to insurers.
- **A-022**: Both plans require pre-authorisation for the knee procedures (synthetic terms).

---

Run `run-20261206-000020-4a851b`. Figures come from the deterministic COB engine; these are estimates, not guarantees of insurer approval.
