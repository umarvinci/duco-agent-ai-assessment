---
name: clinical-compliance
description: Validate diagnosis and procedure codes against the small versioned reference dataset, distinguish extracted from inferred codes, detect missing clinical evidence and pre-authorization requirements, and draft clinically grounded documents that require review. Use when touching clinical codes, the reference dataset, evidence checks, authorization rules or clinical wording in letters.
---

# Clinical Compliance

Never invent diagnoses, procedures, codes, provider names, signatures or medical facts.
Read `.claude/rules/insurance-compliance.md` first.

## Trigger conditions
- Adding/changing code validation, the reference dataset or code inference.
- Missing-evidence or pre-authorization logic.
- Any clinical statement in generated letters or summaries.

## Required inputs
- Extraction result with candidate codes and evidence references.
- Reference dataset `data/reference/clinical_codes_v<N>.json` (versioned; each entry:
  `code`, `system`, `description`, `source`, `source_version`, `retrieved_on`).
- Synthetic policy rules for evidence and authorization requirements (assumption IDs).

## Procedure
1. **Code systems.** Prefer openly usable systems (e.g. ICD-10-CM, HCPCS Level II).
   Do not copy licensed code sets (e.g. CPT descriptors) into the repo; use synthetic
   procedure identifiers instead and note it in `docs/ASSUMPTIONS.md`.
2. **Dataset discipline.** Add entries only after checking an authoritative published
   source; record source and version. Never let an LLM author dataset entries.
3. **Validate** each candidate code: format check per system, then lookup. Unknown codes
   are `invalid` or `not_in_reference`, never auto-corrected silently.
4. **Provenance.** `provenance="extracted"` only when the code text appears in the
   document (with evidence ref). Codes suggested from narrative text are `inferred`, carry
   confidence and the supporting quote, and default to `needs_review`.
5. **Evidence gaps.** Compare required evidence per policy rule (e.g. discharge summary for
   inpatient, referral for specialist) against documents present; list missing items.
6. **Authorization.** Flag services that synthetic rules mark as requiring
   pre-authorization; report "authorization reference not found" rather than assuming.
7. **Drafting.** Letters/summaries cite only validated codes and documented facts, use
   neutral language ("submitted for review"), include a "draft - requires review" marker,
   and never include signatures or approval guarantees.

## Validation criteria
- Tests: valid code, malformed code, unknown code, extracted vs inferred provenance,
  missing evidence detection, authorization-required flag.
- Inferred codes cannot reach a final (non-provisional) result without `confirmed` status.
- Generated drafts contain no codes or provider names absent from inputs (test by set
  comparison).

## Expected outputs
- `ClinicalFinding` / `CodeValidation` models with provenance, confidence, review status.
- Updated reference dataset version (new file, never edited in place) and changelog line.
- Tests in `tests/unit/clinical/`; assumptions documented.
