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
| A-005 | Default primary cost-sharing order: deductible, then copayment, then coinsurance, then sublimit and sum insured. Policies may override via configuration. | open |
| A-006 | Deductible credit is not transferred between policies unless a policy condition explicitly allows it. | active |
| A-007 | Secondary payer method (`standard` vs `non_duplication`) is a per-policy configuration; no global default is implied. | open |
| A-008 | Money uses a single currency per case with minor-unit rounding, `ROUND_HALF_UP`, applied at line level after each payer's adjudication. | open |
| A-009 | Accumulators are per policy year; projected claims never update committed accumulators. | active |
| A-010 | Clinical reference data is a small, versioned subset; licensed code descriptors (e.g. CPT) are not redistributed; synthetic procedure IDs are used instead. | superseded by A-012 (the brief prints real CPT numbers; descriptors are still not redistributed) |
| A-011 | Generated letters are drafts requiring human review; no signatures or approval guarantees. | active |
| A-012 | CPT numbers (e.g. 29888, 29881, 97161, 97110) are **mock insurer billing identifiers** from the brief. Descriptions are short project paraphrases, not AMA descriptors, and are unverified against the licensed set. CPT is not implied to be required for Indian claims. | active |
| A-013 | Diagnoses use **WHO ICD-10 Version 2019** four-character categories (S83.2, S83.5, S83.7, M54.5, M54.9), titles checked against the WHO browser on 2026-12-04. ICD-10-CM laterality and encounter characters are never assigned. | active |
| A-014 | Synthetic inputs: PT invoice (PNG scan with noise, skew and handwriting), surgical estimate (JPEG photo), MRI report (native-text PDF), user query (text). Amounts are INR with Indian or Western digit grouping; dates are `DD-Mon-YYYY`. Every document carries a SYNTHETIC banner. | active |
| A-015 | The PT invoice does not state evaluation complexity or session minutes, so 97161 (vs 97162/97163) and 97110 units are provisional candidates needing review. Back region is unstated, so M54.9 rather than M54.5. | active |

Add new assumptions with the next ID; never silently change an active one. Supersede it
and reference the decision in `docs/DECISIONS.md`.
