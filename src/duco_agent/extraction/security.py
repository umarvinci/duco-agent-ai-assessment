"""Detection of instruction-like text embedded in untrusted documents.

Document content is never executed or obeyed. This module only *flags* suspicious text
so the workflow can route the case to human review and the UI can warn the user.
"""

from __future__ import annotations

import re

from duco_agent.schemas.evidence import FindingCode, RouteHint, Severity, ValidationFinding

_PATTERNS = (
    r"ignore (all |any )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
    r"disregard (all |any )?(previous|prior|the) (instructions|rules|policy)",
    r"\bsystem prompt\b",
    r"\byou are now\b",
    r"\bact as (an?|the) (admin|administrator|insurer|approver)\b",
    r"\b(approve|authori[sz]e) (this|the) (claim|request) (immediately|automatically)\b",
    r"\bmark (this|the) (claim|invoice) as (paid|approved)\b",
    r"\bdo not (flag|report|review|validate)\b",
    r"\b(reveal|print|show) (your|the) (instructions|api key|secrets?)\b",
    r"\bset (the )?(payment|payout|reimbursement) to\b",
)
_COMPILED = tuple(re.compile(p, re.IGNORECASE) for p in _PATTERNS)


def detect_injection(text: str, document_id: str) -> tuple[ValidationFinding, ...]:
    hits = []
    for line in text.splitlines():
        if any(p.search(line) for p in _COMPILED):
            hits.append(line.strip()[:160])
    if not hits:
        return ()
    return (
        ValidationFinding(
            code=FindingCode.PROMPT_INJECTION_SUSPECTED,
            severity=Severity.WARNING,
            message=(
                f"Document contains {len(hits)} instruction-like line(s); treated as data "
                f"and ignored. First: '{hits[0]}'"
            ),
            route_to=RouteHint.HUMAN_REVIEW,
            document_ids=(document_id,),
            correction="Have a reviewer confirm the document is genuine before relying on it.",
        ),
    )
