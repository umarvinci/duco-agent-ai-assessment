"""Build a reference ``CaseResult`` without running the agent graph (for output tests).

Uses the real parsers, clinical coder, claim builder, COB engine and case assembler on
synthetic text that mirrors the official inputs.
"""

from __future__ import annotations

from datetime import UTC, datetime

from cob_helpers import load_reference as load_policies
from helpers import lines

from duco_agent.clinical.coding import ClinicalCodingService
from duco_agent.clinical.reference import load_reference
from duco_agent.domain.scenarios import PriorityMode, employee_first_scenario, optimise
from duco_agent.extraction.parsers import parse_billing, parse_radiology
from duco_agent.schemas.case import CaseResult, Issue, PolicySnapshot, WorkflowStatus
from duco_agent.schemas.documents import (
    DocumentExtraction,
    DocumentMetadata,
    DocumentType,
    FileKind,
)
from duco_agent.schemas.evidence import ExtractionMethod, RouteHint, Severity
from duco_agent.tools.case import (
    assemble_case,
    authorizations_from_terms,
    memberships_from,
)
from duco_agent.tools.claims import build_claims

INVOICE = (
    "Synthetic Spine & Sports Physiotherapy Clinic",
    "Invoice No: SYN-PT-2026-0412",
    "Invoice Date: 28-Nov-2026",
    "Patient Name: Priya Sen",
    "Referred For: Chronic back pain",
    "05-Oct-2026 Physical therapy evaluation 1 3,000.00 3,000.00",
    "07-Oct-2026 to 28-Oct-2026 Therapeutic exercise session 5 3,000.00 15,000.00",
    "04-Nov-2026 to 25-Nov-2026 Therapeutic exercise session 4 3,000.00 12,000.00",
    "Total Charges: INR 30,000.00",
    "Payment Status: UNPAID",
)
ESTIMATE = (
    "Synthetic Orthopaedic Surgery Unit (fictional)",
    "Estimate No: SYN-EST-2026-1187",
    "Patient Name: Aarav Sen",
    "CPT 29888 Arthroscopic ACL reconstruction 1 3,50,000.00",
    "CPT 29881 Arthroscopic meniscectomy 1 1,00,000.00",
    "Total Estimated Charges: INR 4,50,000.00",
)
MRI = (
    "Patient Name: Aarav Sen",
    "Study: MRI knee (side not stated in the synthetic source record)",
    "Exam Date: 18-Nov-2026",
    "Findings:",
    "There is a complete tear of the anterior cruciate ligament.",
    "There is a tear of the medial meniscus.",
    "Impression:",
    "Complete ACL tear. Medial meniscus tear.",
)


def _ex(doc_id: str, kind: DocumentType, content) -> DocumentExtraction:
    return DocumentExtraction(
        metadata=DocumentMetadata(
            document_id=doc_id,
            original_filename=f"{doc_id}.png",
            safe_filename=f"{doc_id}.png",
            file_kind=FileKind.PNG,
            media_type="image/png",
            size_bytes=1,
            sha256=doc_id.ljust(64, "0"),
        ),
        document_type=kind,
        content=content,
        primary_method=ExtractionMethod.OCR,
        confidence=0.95,
    )


def reference_extractions() -> list[DocumentExtraction]:
    return [
        _ex(
            "inv",
            DocumentType.BILLING_INVOICE,
            parse_billing(lines(*INVOICE, doc_id="inv"), is_estimate=False),
        ),
        _ex(
            "est",
            DocumentType.SURGICAL_ESTIMATE,
            parse_billing(lines(*ESTIMATE, doc_id="est"), is_estimate=True),
        ),
        _ex("mri", DocumentType.RADIOLOGY_REPORT, parse_radiology(lines(*MRI, doc_id="mri"))),
    ]


def reference_case(mode: PriorityMode = PriorityMode.POLICYHOLDER_CHOICE) -> CaseResult:
    extractions = reference_extractions()
    coding = ClinicalCodingService(load_reference()).code_case(extractions)
    claims = build_claims(extractions, coding)
    policies, states = load_policies()
    now = datetime(2026, 12, 5, tzinfo=UTC)
    snapshots = {
        pid: PolicySnapshot(
            terms=policies[pid], balances=states[pid], source="test", retrieved_at=now
        )
        for pid in policies
    }
    domain_claims = [c.claim for c in claims]
    issues = (
        Issue(
            issue_id="clinical-review",
            severity=Severity.WARNING,
            route_to=RouteHint.HUMAN_REVIEW,
            message="Inferred procedure codes for physiotherapy need review.",
            blocking=False,
            source="clinical_coding",
        ),
    )
    return assemble_case(
        run_id="test-run",
        status=WorkflowStatus.COMPLETED_PROVISIONAL,
        extractions=extractions,
        coding=coding,
        claims=claims,
        snapshots=snapshots,
        memberships=memberships_from(snapshots, ["Priya Sen", "Aarav Sen"]),
        authorizations=authorizations_from_terms(claims, snapshots),
        baseline=employee_first_scenario(domain_claims, policies, states),
        optimization=optimise(domain_claims, policies, states),
        selected_mode=mode,
        issues=issues,
    )
