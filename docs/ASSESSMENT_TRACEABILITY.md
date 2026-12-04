# Assessment Traceability

Maps each rubric criterion to the capabilities and evidence that will substantiate it.
Status: `missing`, `partial`, `evidenced` (only with code + tests that ran + artefacts).
Update via the `assessment-audit` skill.

| Criterion (weight) | Required capability | Planned evidence | Status |
|---|---|---|---|
| Agentic autonomy (40%) | State-dependent routing across different inputs | Routing eval tests asserting node sequences | missing |
| | Model-driven tool selection (adjudicate / simulate / optimise / request evidence) | Tool-call traces, integration tests with stub model | missing |
| | Reflection, bounded repair loops, retry limits | Intake-level only so far: bounded, validation-driven re-extraction with recorded attempts and route hints; graph-level loops arrive in Phase 5 | partial |
| | Human-review interrupt and resume from checkpoint | Resume test, demo transcript | missing |
| | Observable execution traces | Trace export per case | missing |
| Multimodal integration (20%) | PNG/JPEG vision extraction with preprocessing | `extraction/preprocess.py`, `extraction/vision.py`, `providers/openai_provider.py`; `tests/integration/test_intake_documents.py` (official PNG/JPEG, rename, perturbation), `tests/unit/test_vision_provider.py` (fake client). Live vision **not yet validated**. | partial |
| | PDF native text + scanned PDF fallback | `extraction/pdf.py`; native MRI PDF read without OCR, scanned PDF rasterised and OCR'd (integration tests) | evidenced |
| | OCR fallback and confidence-based recovery | `extraction/intake.py` strategy chain (D-009), repair (D-010); scripted recovery, OCR crash, unreadable scan and vision-failure fallback tests | evidenced (offline) |
| | Evidence references per field | `schemas/evidence.py` `Extracted[T]` with evidence, confidence, provenance, review status; display arrives in Phase 7 | partial |
| Math & compliance (20%) | Decimal-only deterministic COB engine | Unit + golden tests | missing |
| | Invariants (conservation, no overpayment, no duplicate indemnity, limits) | Hypothesis property tests | missing |
| | Ordering rules (employee-first mock, patient-selectable), secondary methods | Golden cases per rule | missing |
| | Actual vs projected scenarios, constrained optimisation | Isolation + optimiser tests | missing |
| | Clinical code validation with provenance and review | `clinical/` + `fixtures/clinical_codes/clinical_codes_v1.json`; `tests/unit/test_clinical_and_case.py` (unknown code rejected, inferred never confirmed, missing laterality, S83.7 combination) | evidenced |
| Output & usability (20%) | Financial summary | Rendered sample | missing |
| | Insurer-specific PDF letters | Sample PDFs, section tests | missing |
| | Accessible Plotly Sankey | HTML artefact, conservation + a11y checks | missing |
| | Playable audio briefing + transcript | Audio artefact, validity test | missing |
| | Cross-modal consistency | Consistency test | missing |
| | One-command offline demo | README command, e2e test | missing |

Engineering foundation (supporting, not scored directly): rules, skills, Git safeguards
and hook tests. **Evidenced** on `feature/project-foundation` (see validation log in
`docs/PROJECT_STATE.md`).

Security (supporting): uploaded content treated as untrusted. Injection text is flagged
(`extraction/security.py`, injection tests), uploads are sniffed by magic bytes and size,
pixel and page limits apply, and LIVE transmission needs an explicit opt-in.
