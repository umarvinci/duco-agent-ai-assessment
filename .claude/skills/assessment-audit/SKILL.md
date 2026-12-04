---
name: assessment-audit
description: Audit DuCO-Agent against the assessment rubric - agentic autonomy 40%, multimodal integration 20%, mathematical and compliance accuracy 20%, output aesthetics and usability 20% - identifying missing capabilities, weaknesses, unsupported assumptions and the concrete evidence needed for each criterion. Use before PRs that complete a phase, before submission, or when asked how the project would score.
---

# Assessment Audit

Be a sceptical evaluator. Score only what is evidenced by code, tests that ran, or
artefacts that exist. Plans and docs are not evidence of implementation.

## Trigger conditions
- End of a development phase, before final submission, or on request.

## Required inputs
- `docs/ASSESSMENT_TRACEABILITY.md`, `docs/PROJECT_STATE.md` (validation log).
- Targeted reads of the graph, extraction, domain engine and output modules.
- Latest real test results (run `uv run pytest -q` if not recorded for this commit).

## Procedure
1. For each criterion, list required capabilities (below) and locate evidence:
   file:line, test name, artefact path, validation-log entry. Mark each
   `evidenced`, `partial`, `claimed-only` or `missing`.
2. **Agentic autonomy (40%)**: state-dependent routing; tool selection by the model;
   reflection/repair loops with bounds; human-review interrupt + resume; checkpointing;
   traces; different inputs -> different paths (routing eval).
3. **Multimodal (20%)**: PNG, JPEG, PDF (native + scanned), text; real content extraction
   (rename/perturb tests); OCR fallback; evidence refs; confidence recovery.
4. **Math & compliance (20%)**: Decimal-only; invariants enforced and property-tested;
   golden hand-derived cases; both COB ordering rules and secondary methods; exclusions,
   sublimits, family limits; actual vs projected; clinical code provenance and review.
5. **Outputs & usability (20%)**: summary clarity; insurer PDFs; accessible Sankey; playable
   audio + transcript; cross-modal consistency test; offline demo command; README quality.
6. Flag **unsupported assumptions** (not in `docs/ASSUMPTIONS.md`), invented facts, and
   any LLM-derived money.
7. Estimate a score per criterion with justification, then the weighted total.
   State confidence and what evidence would raise it.
8. Produce a prioritized gap list: impact on weighted score / effort.

## Validation criteria
- Every positive claim cites concrete evidence; no credit for TODOs or docs alone.
- Distinguish simulated (stub model) from live validation explicitly.
- Weighted total = 0.4*A + 0.2*M + 0.2*C + 0.2*O, computed correctly.

## Expected outputs
- Audit report (in chat, or `docs/audits/AUDIT_<YYYY-MM-DD>.md` if asked) with a criterion
  table, evidence links, gaps, risks and the next 3-5 highest-leverage tasks.
- Updates to the status columns of `docs/ASSESSMENT_TRACEABILITY.md`.
