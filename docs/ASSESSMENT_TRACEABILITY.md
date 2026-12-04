# Assessment Traceability

Maps each rubric criterion to the capabilities and evidence that will substantiate it.
Status: `missing`, `partial`, `evidenced` (only with code + tests that ran + artefacts).
Update via the `assessment-audit` skill.

| Criterion (weight) | Required capability | Planned evidence | Status |
|---|---|---|---|
| Agentic autonomy (40%) | State-dependent routing across different inputs | Routing eval tests asserting node sequences | missing |
| | Model-driven tool selection (adjudicate / simulate / optimise / request evidence) | Tool-call traces, integration tests with stub model | missing |
| | Reflection, bounded repair loops, retry limits | Max-attempt tests, trace logs | missing |
| | Human-review interrupt and resume from checkpoint | Resume test, demo transcript | missing |
| | Observable execution traces | Trace export per case | missing |
| Multimodal integration (20%) | PNG/JPEG vision extraction with preprocessing | Fixture tests, rename/perturb tests | missing |
| | PDF native text + scanned PDF fallback | Modality tests | missing |
| | OCR fallback and confidence-based recovery | Failing-client tests | missing |
| | Evidence references per field | Schema + output display | missing |
| Math & compliance (20%) | Decimal-only deterministic COB engine | Unit + golden tests | missing |
| | Invariants (conservation, no overpayment, no duplicate indemnity, limits) | Hypothesis property tests | missing |
| | Ordering rules (employee-first mock, patient-selectable), secondary methods | Golden cases per rule | missing |
| | Actual vs projected scenarios, constrained optimisation | Isolation + optimiser tests | missing |
| | Clinical code validation with provenance and review | Clinical unit tests, versioned dataset | missing |
| Output & usability (20%) | Financial summary | Rendered sample | missing |
| | Insurer-specific PDF letters | Sample PDFs, section tests | missing |
| | Accessible Plotly Sankey | HTML artefact, conservation + a11y checks | missing |
| | Playable audio briefing + transcript | Audio artefact, validity test | missing |
| | Cross-modal consistency | Consistency test | missing |
| | One-command offline demo | README command, e2e test | missing |

Engineering foundation (supporting, not scored directly): rules, skills, Git safeguards
and hook tests. **Evidenced** on `feature/project-foundation` (see validation log in
`docs/PROJECT_STATE.md`).
