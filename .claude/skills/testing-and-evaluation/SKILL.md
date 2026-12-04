---
name: testing-and-evaluation
description: Create targeted unit, property-based, integration, adversarial, regression, agent-routing and end-to-end tests and evaluations for DuCO-Agent, with deterministic golden fixtures and mutation-sensitive financial assertions, and record actual execution results distinguishing simulated (mocked) from live validation. Use when writing tests, evaluating agent behaviour, preparing demo evidence or investigating failures.
---

# Testing and Evaluation

Read `.claude/rules/testing.md` first. Evidence must be real: record what ran, when, on
which commit, and whether models were mocked or live.

## Trigger conditions
- New feature or bug fix (tests first or alongside).
- Agent routing/recovery changes; extraction accuracy work.
- Preparing PR validation or assessment evidence.

## Required inputs
- The behaviour under test and its acceptance criteria.
- Relevant invariants (`insurance-compliance.md`) and fixtures.
- Available fakes/stubs for LLM, OCR, TTS adapters.

## Procedure
1. **Pick the layer** (unit/property/integration/e2e) and keep the test as small as the
   behaviour allows.
2. **Golden fixtures:** synthetic inputs + expected outputs derived independently (hand
   calculation written in the fixture's `derivation` field). Never generate expectations
   by running the code under test.
3. **Property tests (Hypothesis):** generate bills, policies, accumulators within bounds;
   assert conservation, no overpayment, limits, non-negativity, idempotent re-run.
4. **Mutation sensitivity:** assert exact Decimal values; include cases that distinguish
   step ordering (deductible before coinsurance), boundary rounding and off-by-one limits.
5. **Adversarial cases:** prompt injection in documents, contradictory totals, duplicate
   claims across policies, wrong currency, absurd amounts, corrupted files, renamed files.
6. **Agent evaluations:** with a stub model, assert visited node sequence per scenario
   (happy path, low confidence -> repair -> review, model failure -> OCR fallback,
   max retries reached). Keep a small table of scenario -> expected route.
7. **Failure injection:** fakes that time out, rate-limit, or return malformed JSON;
   assert bounded retries and correct recovery path.
8. **E2E demo test:** offline run from sample documents to all outputs; assert files exist
   and cross-modal figures agree.
9. **Run focused tests**, then the full default suite at PR boundary.
10. **Record results** in `docs/PROJECT_STATE.md` (Validation log): date, commit, command,
    pass/fail counts, `simulated` or `live (model, date)`.

## Validation criteria
- New tests fail against a deliberately broken implementation (sanity check once).
- Default suite has no network or paid calls (`-m 'not live'`).
- No expected value changed to accommodate a bug.

## Expected outputs
- Tests and fixtures under `tests/`; routing scenario table in the test module docstring.
- Validation log entry with real command output summary.
- Regression test for every fixed bug, named after the defect.
