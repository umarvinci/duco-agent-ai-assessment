---
paths:
  - "**/*.py"
  - "pyproject.toml"
  - "uv.lock"
---

# Coding Standards (Python)

## Toolchain
- Python **3.12** (`.python-version`, `requires-python = ">=3.12,<3.13"`).
- **uv** for environments and dependencies: `uv sync`, `uv add <pkg>`, `uv run <cmd>`.
  Commit `uv.lock`. Never `pip install` into the project environment.
- **Ruff** for lint and format: `uv run ruff check .` and `uv run ruff format .`
  (config in `pyproject.toml`). Fix findings; do not blanket-`noqa`.
- Add a dependency only when it removes real complexity; record notable ones in
  `docs/DECISIONS.md`.

## Types and validation
- Annotate every function signature and public attribute. No implicit `Any` at boundaries.
- Pydantic v2 models for all data crossing a boundary (LLM output, files, API, config).
  Use `model_config = ConfigDict(extra="forbid", frozen=True)` for domain value objects.
- LLM outputs must be parsed into Pydantic schemas (structured output / tool calling);
  never regex free-form prose into financial values.
- Money is `decimal.Decimal` (see `insurance-compliance.md`); never `float`.
- Prefer `Enum`/`Literal` for closed sets (payer role, claim status, review status).

## Architecture layers (dependency direction: inward only)
| Layer | Responsibility | May import |
|---|---|---|
| `domain` | Pure models, COB/adjudication rules, invariants. No I/O, no LLM. | stdlib, pydantic |
| `infrastructure` | LLM/vision clients, OCR, PDF, storage, TTS adapters. | domain |
| `orchestration` | LangGraph state, nodes, routing, tools wrapping domain services. | domain, infrastructure interfaces |
| `presentation` | API/UI, PDF letters, Sankey, audio, CLI. | domain, orchestration |

- `domain` must stay deterministic and importable without network or API keys.
- Business logic lives in exactly one place; presentation formats results, never recomputes.

## Dependency injection
- External services are `typing.Protocol` interfaces injected via constructors or factory
  functions; no module-level clients or hidden globals.
- Configuration via a single Pydantic settings object read from environment variables.
- Tests inject fakes; the offline demo injects deterministic/stub adapters.

## Errors, retries, logging
- Raise specific exceptions (`ExtractionError`, `PolicyRuleError`, `ModelUnavailableError`),
  never bare `except:` or `except Exception: pass`.
- Retries only for transient external failures, bounded (max attempts + backoff + timeout),
  and visible in traces. Never retry deterministic validation failures.
- Structured logging (`logging` with JSON-friendly `extra`), with redaction of API keys,
  names, member IDs, diagnoses and document text. Log identifiers and hashes, not content.

## Simplicity
- Functions over classes unless state or a Protocol implementation is needed.
- No speculative abstraction layers, plugin systems or packages for single use.
- No duplicated business rules; no dead code or commented-out code in commits.
- Docstrings for public functions explain *why* and units/currency, not restate the code.
