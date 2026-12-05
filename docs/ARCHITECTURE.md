# Architecture

> Status: **target design**, except sections marked *implemented*.
> Update this file when the implementation diverges.

## Principles
- **LLM reasons, code calculates.** Models extract, classify, route and draft; the
  deterministic domain engine produces every monetary figure.
- **One canonical result.** `AdjudicationResult` feeds every output modality.
- **Untrusted inputs.** Document content is data, never instructions.
- **Offline-first demo.** Stub adapters let the whole pipeline run without keys.

## Layers
| Layer | Contents | Depends on |
|---|---|---|
| domain | Pydantic models, policy conditions, adjudication/COB engine, invariants, optimizer | stdlib, pydantic |
| infrastructure | Vision/LLM client, OCR, PDF parsing, TTS, storage (Protocol implementations) | domain |
| orchestration | LangGraph state, nodes, routers, tools, checkpointer, traces | domain, infra Protocols |
| presentation | CLI/API/UI, summary, PDF letters, Plotly Sankey, audio | domain, orchestration |

## Planned agent graph
```mermaid
flowchart TD
    ingest[Ingest & detect type] --> extract[Extract: vision / PDF text / OCR]
    extract --> validate{Validate & critic}
    validate -- low confidence / inconsistent --> repair[Focused re-extraction]
    repair --> validate
    validate -- retries exhausted / injection / inferred codes --> review[Human review interrupt]
    validate -- ok --> clinical[Clinical code & evidence checks]
    review --> clinical
    clinical --> plan[Agent planner: choose tools]
    plan -- adjudicate --> cob[COB engine tool]
    plan -- simulate / optimise --> sim[Scenario & optimiser tools]
    sim --> plan
    cob --> check{Invariant check}
    check -- fail --> review
    check -- pass --> outputs[Summary, letters, Sankey, audio]
    outputs --> consistency{Cross-modal consistency}
```
Routing is state-dependent (confidence, findings, attempts, scenario requests); retries
are bounded and every route decision is recorded in the trace.

## Cross-cutting
- Configuration: one Pydantic settings object from environment variables.
- Logging: structured, PHI and secrets redacted.
- Checkpointing: in-memory for tests, SQLite for demo; one thread per case.

## Intake (implemented, Phase 2)
`IntakeService.process(upload, document_id) -> DocumentExtraction` runs these steps:
1. validate the upload (magic bytes, size)
2. read it: text, native PDF text, or a rasterised page
3. run the bounded strategy chain (D-009): validate after each attempt, then try the
   next strategy
4. as a last resort, apply the constrained repair (D-010)
5. add injection findings
6. compute `review_required`

`validate_case` adds cross-document checks: duplicates, unknown or mismatched patients,
and missing documents for the stated intents. `ClinicalCodingService.code_case` validates
printed codes and proposes INFERRED candidates that need review. Findings carry
`route_to` hints for the Phase 5 graph.

## Repository tooling (implemented)
- `.githooks/` + `scripts/install-hooks.sh`; `.claude/` rules, skills, settings, guard hook.
- `.github/workflows/ci.yml`: ruff + pytest on pull requests.
