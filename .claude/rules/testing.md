---
paths:
  - "tests/**"
  - "**/test_*.py"
  - "**/conftest.py"
  - "pyproject.toml"
---

# Testing Rules

## Test layers
| Layer | Location | Scope |
|---|---|---|
| Unit | `tests/unit/` | Pure domain functions, schemas, rule steps. Fast, no I/O. |
| Property-based | `tests/property/` | Hypothesis: invariants over generated bills/policies. |
| Integration | `tests/integration/` | Adapters with fakes; graph routing with stub LLM. |
| End-to-end | `tests/e2e/` (`@pytest.mark.e2e`) | Offline demo: document -> outputs. |
| Live | any, `@pytest.mark.live` | Real paid model calls; excluded by default. |
| Hooks | `tests/hooks/` | Git hooks and Claude guard. |

## Determinism
- Fixtures are synthetic, versioned under `tests/fixtures/` and never depend on time,
  network, randomness or file ordering. Seed Hypothesis/random where used; freeze dates.
- Golden expected values are computed **independently** (by hand or a separate worked
  derivation documented next to the fixture), never by running the implementation.
- Fixture inputs must exercise real extraction; tests must still pass if a fixture file is
  renamed (no filename-keyed behaviour).

## External services
- The default suite (`uv run pytest`, `-m 'not live'`) makes **no paid LLM or network
  calls**. Inject fakes via Protocols; patch at the adapter boundary only.
- Live tests need an explicit opt-in (`uv run pytest -m live`) and record the model, date
  and result in `docs/PROJECT_STATE.md`.

## Required coverage areas
- Financial conservation and every invariant in `insurance-compliance.md`.
- Deductible/copay/coinsurance ordering, exclusions, exhausted and partially exhausted
  limits, shared family limits, zero and boundary amounts, rounding edges.
- Invalid inputs: malformed files, missing fields, negative/absurd amounts, wrong currency.
- External failures: timeouts, rate limits, malformed model JSON, OCR failure.
- Agent recovery: retry bounds, repair loops, human-review routing, prompt-injection text.
- Cross-modal agreement: letters, Sankey and audio show the canonical figures.

## Integrity
- Never change an expected outcome to make a wrong implementation pass. If an expectation
  is wrong, fix it in a separate commit explaining the corrected derivation.
- Never skip, xfail or delete failing tests to go green without recording why in
  `docs/PROJECT_STATE.md`.
- Mutation-sensitive tests: assertions on exact Decimal values, not just "is positive".

## Running tests
- During development: focused runs (`uv run pytest tests/unit/test_x.py -k name -q`).
- At PR boundaries: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`.
- Report actual commands and outcomes; distinguish simulated (mocked) from live validation.
