# DuCO-Agent

Agentic, multimodal health-insurance **Coordination of Benefits** assistant, built as a
technical assessment. All policies and documents are synthetic (see
[docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md)).

**Status:** engineering foundation only. The application is not implemented yet. See
[docs/PROJECT_STATE.md](docs/PROJECT_STATE.md).

## Setup
```bash
uv sync                    # Python 3.12 environment from uv.lock
scripts/install-hooks.sh   # activate versioned Git hooks (.githooks/)
uv run pytest              # offline test suite (no paid model calls)
```

## Documentation
- [Architecture](docs/ARCHITECTURE.md): target design and layers
- [Decisions](docs/DECISIONS.md): ADR log, including Git safeguard limitations
- [Assumptions](docs/ASSUMPTIONS.md): synthetic policy and COB assumptions
- [Assessment traceability](docs/ASSESSMENT_TRACEABILITY.md): rubric to evidence map
- [CLAUDE.md](CLAUDE.md) and [.claude/](.claude/): AI-assisted development rules and skills

## Contributing
Development happens on `feature/`, `fix/`, `test/` or `docs/` branches with Conventional
Commits. Changes reach `main` only through pull requests. See
[.claude/rules/git-workflow.md](.claude/rules/git-workflow.md).
