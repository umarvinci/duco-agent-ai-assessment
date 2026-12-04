# Architecture

> Status: **target design**. Nothing below is implemented yet unless marked otherwise.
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

## Repository tooling (implemented)
- `.githooks/` + `scripts/install-hooks.sh`; `.claude/` rules, skills, settings, guard hook.
- `.github/workflows/ci.yml`: ruff + pytest on pull requests.
