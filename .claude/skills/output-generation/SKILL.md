---
name: output-generation
description: Generate DuCO-Agent outputs from the canonical adjudication result - professional financial summary, insurer-specific PDF claim letters, accessible Plotly Sankey diagram of money flow, and a playable patient-friendly audio briefing with transcript - and verify all modalities agree. Use when creating or changing any report, letter, chart, audio or UI presentation.
---

# Output Generation

Output aesthetics and usability are 20% of the grade. Every modality renders the **same
canonical `AdjudicationResult`**; presentation never recomputes money.

## Trigger conditions
- New or changed summary, letter, chart, audio or UI view.
- Any output disagreeing with the engine or another output.

## Required inputs
- Canonical `AdjudicationResult` (per-payer, per-line amounts, trace, assumption IDs,
  review status / provisional flag).
- Branding-neutral style settings (no real insurer logos or names unless synthetic).

## Procedure
1. **Canonical view model.** Build one presentation DTO from the result (formatted Decimal
   strings with currency, payer names, statuses). All modalities consume this DTO.
2. **Financial summary.** Plain-language headline (total billed, insurers paid, you pay),
   per-payer table, exclusions with reasons, assumptions and provisional/review banner.
3. **Insurer PDF letters.** One per payer: claim reference, member (synthetic), service
   lines, amount claimed from this payer, primary EOB amounts for secondary letters,
   evidence list, missing documents. Marked "Draft - requires review"; no signatures.
   Deterministic template rendering; LLM may only polish non-numeric prose, then numbers
   are re-inserted from the DTO.
4. **Sankey diagram (Plotly).** Nodes: Bill -> Ineligible / Eligible -> each insurer /
   patient. Flow values from DTO (convert Decimal to float **only** at the plotting
   boundary). Accessibility: colour-blind-safe palette, labels with amounts, title and
   description, plus an equivalent data table/text alternative. Export HTML (and PNG if
   available).
5. **Audio briefing.** Script templated from the DTO (numbers spoken from canonical
   values, short sentences, no jargon), then TTS. Offline fallback engine for the demo.
   Always ship the transcript next to the audio file; audio must be playable (verify
   duration > 0 and valid container).
6. **Consistency check.** Extract figures back from each output (PDF text, Sankey trace
   values, transcript) and compare to the DTO; mismatch fails generation.

## Validation criteria
- Test that summary, each letter, Sankey flows and transcript totals equal canonical
  values exactly (string compare after formatting).
- Sankey flows conserve: inflow of each node equals outflow.
- PDFs open and contain required sections; audio file is valid and non-empty.
- Provisional results visibly marked in every modality.
- Accessibility check: contrast, text alternative present, no information conveyed by
  colour alone.

## Expected outputs
- Generator functions in the presentation layer; artefacts under `outputs/<case_id>/`
  (gitignored) for demos.
- Cross-modal consistency tests in `tests/integration/outputs/`.
- Screenshots or sample artefacts referenced in `docs/ASSESSMENT_TRACEABILITY.md`.
