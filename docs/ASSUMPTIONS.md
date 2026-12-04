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
| A-010 | Clinical reference data is a small, versioned subset; licensed code descriptors (e.g. CPT) are not redistributed; synthetic procedure IDs are used instead. | active |
| A-011 | Generated letters are drafts requiring human review; no signatures or approval guarantees. | active |

Add new assumptions with the next ID; never silently change an active one. Supersede it
and reference the decision in `docs/DECISIONS.md`.
