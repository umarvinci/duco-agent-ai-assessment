# Assumptions

All policy terms, COB rules and data in this project are **synthetic** for an assessment.
They are not real insurance products, regulations or legal requirements. Cite IDs in code,
fixtures and outputs that depend on them. Status: `active`, `superseded`, `open`.

| ID | Assumption | Status |
|---|---|---|
| A-001 | All policies, members, providers and documents are synthetic; no real PHI is used. | active |
| A-002 | Policies are indemnity-type: total reimbursement across policies cannot exceed actual eligible expense. | active |
| A-003 | Default payer order follows a **mock employee-first rule** (employer-sponsored policy primary). This is a project rule, not a regulation. | active |
| A-004 | Where every applicable synthetic policy permits it, the patient may select the primary insurer; the system shows both orderings. | active |
| A-005 | Cost sharing per claim line, in order: exclusion, deductible, copayment, coinsurance, then OPD sublimit, per-procedure limit and family sum insured. Accumulators decrease by the amount actually paid. | active (implemented in `domain/adjudication.py`) |
| A-006 | Deductible credit is not transferred between policies unless a policy condition explicitly allows it. | active |
| A-007 | Secondary payer method (`standard` vs `non_duplication`) is a per-policy configuration; no global default is implied. | superseded by A-017 (methods `RESIDUAL_ADJUDICATION`, the default, and `BENEFIT_CAP`, per policy) |
| A-008 | Money uses a single currency (INR) per case. The insurer benefit is rounded to the paisa (`ROUND_HALF_UP`) once per line, after coinsurance; no other intermediate rounding. | active |
| A-009 | Accumulators are per policy year; projected claims never update committed accumulators. | active |
| A-010 | Clinical reference data is a small, versioned subset; licensed code descriptors (e.g. CPT) are not redistributed; synthetic procedure IDs are used instead. | superseded by A-012 (the brief prints real CPT numbers; descriptors are still not redistributed) |
| A-011 | Generated letters are drafts requiring human review; no signatures or approval guarantees. | active |
| A-012 | CPT numbers (e.g. 29888, 29881, 97161, 97110) are **mock insurer billing identifiers** from the brief. Descriptions are short project paraphrases, not AMA descriptors, and are unverified against the licensed set. CPT is not implied to be required for Indian claims. | active |
| A-013 | Diagnoses use **WHO ICD-10 Version 2019** four-character categories (S83.2, S83.5, S83.7, M54.5, M54.9), titles checked against the WHO browser on 2026-12-04. ICD-10-CM laterality and encounter characters are never assigned. | active |
| A-014 | Synthetic inputs: PT invoice (PNG scan with noise, skew and handwriting), surgical estimate (JPEG photo), MRI report (native-text PDF), user query (text). Amounts are INR with Indian or Western digit grouping; dates are `DD-Mon-YYYY`. Every document carries a SYNTHETIC banner. | active |
| A-015 | The PT invoice does not state evaluation complexity or session minutes, so 97161 (vs 97162/97163) and 97110 units are provisional candidates needing review. Back region is unstated, so M54.9 rather than M54.5. | active |
| A-016 | Policy balances (remaining sum insured, OPD sublimit, deductibles) are the brief's synthetic remaining amounts; annual amounts are used only after a policy-year reset. Fixtures: `fixtures/policies/`. | active |
| A-017 | A secondary payer applies its own remaining deductible and coinsurance to each line's unpaid residual (`RESIDUAL_ADJUDICATION`); `BENEFIT_CAP` (own benefit on the full line, capped at the residual) is available per policy. Deductible credit between payers only when `credit_other_payer_deductible` is set. | active |
| A-018 | Deductibles are per member and policy; the sum insured and OPD sublimit are shared by the family on each policy. | active |
| A-019 | The planned surgery has no date; it is assumed to fall in the current policy year (2026-04-01 to 2027-03-31). | active |
| A-020 | Completed physiotherapy is outpatient (OPD, subject to the OPD sublimit); the planned surgery is inpatient/day-care (IPD, sum insured only). | active |
| A-021 | Completed (actual) care is coordinated before planned (projected) care, then by service date; projected claims never change committed balances. Nothing is submitted to any insurer. | active |
| A-022 | Both synthetic plans require pre-authorisation for the knee procedures (29888, 29881, 29880) and list synthetic document checklists; completed care is claimed as reimbursement. | active |

Add new assumptions with the next ID; never silently change an active one. Supersede it
and reference the decision in `docs/DECISIONS.md`.
