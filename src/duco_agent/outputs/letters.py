"""Draft insurer letters (pre-authorisation and reimbursement) from the canonical case.

Content rules (brief section 16, clinical-compliance skill):
- Every amount is copied from ``CaseResult`` (claim lines, payer line payments, claim
  totals); ``LetterContent.amounts`` lists each printed figure so tests can compare.
- Clinical text is limited to extracted facts and their evidence quotes; codes carry their
  provenance and review status. Nothing is invented: provider names, registration numbers,
  signatures, laterality, dates and medical-necessity statements are placeholders.
- Completed care is a reimbursement claim, never a prospective pre-authorisation request.
- Letters are drafts; no approval decision is made or implied.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from xml.sax.saxutils import escape

from pydantic import BaseModel, ConfigDict
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    KeepTogether,
    ListFlowable,
    ListItem,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from duco_agent.clinical.coding import CodeCandidate
from duco_agent.domain.adjudication import ClaimResult, PayerResult
from duco_agent.domain.claims import ClaimStatus
from duco_agent.outputs.summary import coordination_rule_text, inr, plan_label, role_name
from duco_agent.schemas.case import Artifact, AuthorizationStatus, CaseResult
from duco_agent.schemas.documents import DocumentType
from duco_agent.schemas.evidence import Provenance

DRAFT_LABEL = (
    "DRAFT - generated from SYNTHETIC records - requires verification by the treating "
    "provider and the policyholder; not submitted to any insurer"
)
NO_DECISION = (
    "This letter requests review only. No authorisation decision has been made, and "
    "approval is not guaranteed."
)
ESTIMATE_NOTE = (
    "Projected figures come from the deterministic coordination engine using synthetic "
    "policy terms. They are estimates, not a guarantee of payment or approval."
)
PROVIDER_PLACEHOLDERS = (
    "Treating surgeon / clinician: [Treating surgeon name - to be completed by provider]",
    "Registration number: [Provider registration number - to be completed by provider]",
    "Treating facility: [Facility name and address - to be completed by provider]",
    "Clinical justification: [Clinical notes and medical-necessity statement - to be "
    "completed by the treating provider]",
    "Provider signature: [Signature - provider to sign after review]",
    "Date of provider review: [Date - to be completed by provider]",
    "Policyholder confirmation: [Policyholder signature - after review of this draft]",
)

LetterKind = Literal[
    "preauthorization", "preauthorization_secondary", "reimbursement", "reimbursement_secondary"
]


class LetterContent(BaseModel):
    """Everything printed in one letter; the PDF renderer adds layout only."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    letter_id: str
    kind: LetterKind
    insurer_id: str
    insurer_name: str
    policy_id: str
    member_id: str
    patient_name: str
    coordination_role: Literal["primary", "secondary"]
    claim_id: str
    title: str
    prepared_on: str = ""
    header: list[tuple[str, str]] = []  # identification block (label, value)
    sections: list[tuple[str, list[str]]]  # heading, paragraphs ("- " prefix = bullet)
    charge_table: list[tuple[str, ...]] = []  # first row is the header
    amounts: dict[str, Decimal]  # every money figure printed, keyed by label
    missing_information: list[str]
    required_documents: list[str]


def _date(value: Any) -> str:
    return value.strftime("%d-%b-%Y") if value else "To be confirmed"


def _dedupe(items: list[str]) -> list[str]:
    return list(dict.fromkeys(i for i in items if i))


def _patient_documents(case: CaseResult, result: ClaimResult) -> set[str]:
    patient = result.claim.patient_name.casefold()
    docs = set(result.claim.document_ids)
    docs.update(
        d.document_id
        for d in case.documents
        if d.patient_name and d.patient_name.casefold() == patient
    )
    return docs


def _candidates(case: CaseResult, patient: str, kind: str) -> list[CodeCandidate]:
    return [c for c in case.coding.for_patient(patient) if c.kind == kind]


def _provenance_text(candidate: CodeCandidate) -> str:
    if candidate.provenance is Provenance.EXTRACTED:
        return "code printed on the source document (extracted)"
    return (
        f"inferred candidate, needs review before use (status {candidate.review_status.value}, "
        f"confidence {candidate.confidence:.2f})"
    )


def _code_label(candidate: CodeCandidate) -> str:
    if candidate.system.value.upper().startswith("ICD"):
        return f"ICD-10 (WHO {candidate.system_version}) {candidate.code}"
    return f"CPT {candidate.code} (mock insurer billing identifier, A-012)"


def _diagnosis_section(case: CaseResult, result: ClaimResult) -> list[str]:
    patient = result.claim.patient_name
    out = []
    for fact in case.coding.facts:
        if (fact.patient_name or "").casefold() != patient.casefold():
            continue
        qualifiers = ", ".join(f"{k}: {v}" for k, v in fact.qualifiers.items())
        sources = "; ".join(_dedupe([f'"{e.text}" ({e.document_id})' for e in fact.evidence]))
        out.append(f"- {fact.label}" + (f" ({qualifiers})" if qualifiers else "") + f". {sources}")
    for candidate in _candidates(case, patient, "diagnosis"):
        label = "Candidate " if candidate.provenance is Provenance.INFERRED else ""
        out.append(
            f"- {label}{_code_label(candidate)} {candidate.title}: {_provenance_text(candidate)}."
        )
    return out or ["- No diagnosis is documented in the available records."]


def _imaging_findings(case: CaseResult, result: ClaimResult) -> list[str]:
    radiology = {
        d.document_id for d in case.documents if d.document_type is DocumentType.RADIOLOGY_REPORT
    } & _patient_documents(case, result)
    quotes = _dedupe(
        [
            f'- "{e.text}" (radiology report, document {e.document_id})'
            for fact in case.coding.facts
            for e in fact.evidence
            if e.document_id in radiology
        ]
    )
    if not quotes:
        return []
    return [
        "Findings quoted from the MRI / radiology report (no other imaging findings are "
        "documented):",
        *quotes,
        "- Laterality: not stated in the report (side not stated); it has not been assumed.",
    ]


def _service_lines(case: CaseResult, result: ClaimResult) -> list[str]:
    claim = result.claim
    candidates = {
        c.code: c
        for c in case.coding.for_patient(claim.patient_name)
        if c.kind == "procedure" and c.document_id in claim.document_ids
    }
    out = []
    for line in claim.lines:
        candidate = candidates.get(line.code or "")
        if candidate is not None:
            prefix = "Candidate " if candidate.provenance is Provenance.INFERRED else ""
            code = f"{prefix}{_code_label(candidate)}: {_provenance_text(candidate)}"
        elif line.code:
            code = f"CPT {line.code} (mock insurer billing identifier, A-012)"
        else:
            code = "no code documented"
        out.append(f"- Line {line.line_id}: {line.description} - {code}.")
    return out


def _amounts_and_table(
    case: CaseResult, result: ClaimResult, payer: PayerResult
) -> tuple[dict[str, Decimal], list[tuple[str, ...]], list[str]]:
    """Money figures copied from the claim result, the charges table and the COB lines."""
    plan = plan_label(case, payer.policy_id)
    projected = result.claim.status is ClaimStatus.PROJECTED
    charge_word = "estimated charge" if projected else "charge"
    amounts: dict[str, Decimal] = {}
    paid_by_line = {lp.line_id: lp.paid for lp in payer.lines}
    table: list[tuple[str, ...]] = [
        ("Line", "Code", "Description", charge_word.capitalize(), f"Projected {plan} payment")
    ]
    for line in result.claim.lines:
        charge_key = f"Line {line.line_id} {charge_word}"
        paid_key = f"Line {line.line_id} projected payment by {plan}"
        amounts[charge_key] = line.amount
        amounts[paid_key] = paid_by_line[line.line_id]
        table.append(
            (
                line.line_id,
                f"CPT {line.code}" if line.code else "-",
                line.description,
                inr(amounts[charge_key]),
                inr(amounts[paid_key]),
            )
        )
    total_key = "Total estimated charges" if projected else "Total charges"
    this_key = f"Projected payment by {plan} ({role_name(payer.rank)})"
    amounts[total_key] = result.billed
    amounts[this_key] = result.paid_by(payer.policy_id)
    table.append(("", "", "Total", inr(amounts[total_key]), inr(amounts[this_key])))

    cob = [f"- {total_key}: {inr(amounts[total_key])}"]
    for other in result.payers:
        key = f"Projected payment by {plan_label(case, other.policy_id)} ({role_name(other.rank)})"
        amounts[key] = result.paid_by(other.policy_id)
        marker = " (this plan)" if other.policy_id == payer.policy_id else ""
        cob.append(f"- {key}{marker}: {inr(amounts[key])}")
    amounts["Projected patient share"] = result.patient_responsibility
    cob.append(f"- Projected patient share: {inr(amounts['Projected patient share'])}")
    cob.append(ESTIMATE_NOTE)
    return amounts, table, cob


def _other_insurance(case: CaseResult, result: ClaimResult, payer: PayerResult) -> list[str]:
    plan = plan_label(case, payer.policy_id)
    out = []
    for other in result.payers:
        if other.policy_id == payer.policy_id:
            continue
        terms = case.policies[other.policy_id].terms
        out.append(
            f"- {result.claim.patient_name} is also covered by {terms.plan_name} "
            f"({terms.insurer_name}), policy ID {other.policy_id}, member ID {other.member_id}; "
            f"that plan is the {role_name(other.rank)} payer for this claim."
        )
    if payer.rank == 1:
        out.append(f"{plan} is asked to adjudicate first as the primary payer.")
    else:
        out.append(
            f"{plan} is asked to consider only the balance remaining after the primary payer's "
            "settlement, so that total reimbursement never exceeds the actual expense."
        )
    out.append(f"Payer order rule: {coordination_rule_text(case, result.claim.claim_id)}")
    return out


def _missing_information(
    case: CaseResult, result: ClaimResult, required_documents: list[str]
) -> list[str]:
    claim = result.claim
    patient_docs = _patient_documents(case, result)
    out = []
    laterality = any(
        f.field == "laterality" and set(f.document_ids) & patient_docs for f in case.coding.findings
    ) or any(
        "laterality" in m.casefold()
        for c in case.coding.for_patient(claim.patient_name)
        for m in c.missing_information
    )
    if laterality:
        out.append(
            "Laterality (side) of the injury is not stated in the source records (side not "
            "stated) - to be confirmed by the treating provider; it has not been assumed."
        )
    if claim.status is ClaimStatus.PROJECTED:
        out += [
            "Treating surgeon name, qualifications and registration number - to be completed "
            "by provider.",
            "Treating facility name and address - to be completed by provider.",
            f"Planned procedure date: {_date(claim.service_date)}.",
            "Treating surgeon's clinical notes and medical-necessity statement are not present "
            "in the available records.",
        ]
    else:
        out.append("Treating clinician name and registration number - to be completed by provider.")
    for candidate in case.coding.for_patient(claim.patient_name):
        if candidate.provenance is Provenance.INFERRED:
            out.append(
                f"{_code_label(candidate)} {candidate.title} is an inferred candidate that "
                "needs coder review before submission."
            )
        out += [m for m in candidate.missing_information if "laterality" not in m.casefold()]
    out += [
        f"Open review item: {issue.message}"
        for issue in case.open_issues
        if not issue.document_ids or set(issue.document_ids) & patient_docs
    ]
    if required_documents:
        out.append("Every supporting document listed above is attached and verified.")
    return _dedupe(out)


def _required_documents(case: CaseResult, claim_id: str, policy_id: str) -> list[str]:
    return _dedupe(
        [
            doc
            for a in case.authorizations
            if a.claim_id == claim_id and a.policy_id == policy_id
            for doc in a.required_documents
        ]
    )


def _authorization_status(case: CaseResult, claim_id: str, policy_id: str) -> tuple[bool, str]:
    reqs = [a for a in case.authorizations if a.claim_id == claim_id and a.policy_id == policy_id]
    required = any(a.status is AuthorizationStatus.REQUIRED_NOT_REQUESTED for a in reqs)
    clause = reqs[0].clause_id if reqs else case.policies[policy_id].terms.clauses.preauthorization
    return required, clause


def _letter(case: CaseResult, result: ClaimResult, payer: PayerResult) -> LetterContent:
    claim = result.claim
    terms = case.policies[payer.policy_id].terms
    member = terms.member_for(claim.patient_name)
    plan = plan_label(case, payer.policy_id)
    role: Literal["primary", "secondary"] = "primary" if payer.rank == 1 else "secondary"
    projected = claim.status is ClaimStatus.PROJECTED
    required, clause = _authorization_status(case, claim.claim_id, payer.policy_id)
    documents = _required_documents(case, claim.claim_id, payer.policy_id)
    amounts, table, cob = _amounts_and_table(case, result, payer)
    codes = " and ".join(f"CPT {line.code}" for line in claim.lines if line.code)

    if projected:
        kind: LetterKind = "preauthorization" if role == "primary" else "preauthorization_secondary"
        prefix = "preauth"
        if role == "primary":
            title = f"Pre-authorisation request - planned procedure ({plan}, primary payer)"
        elif required:
            title = (
                f"Pre-authorisation and secondary coverage coordination request - planned "
                f"procedure ({plan}, secondary payer)"
            )
        else:
            title = f"Secondary coverage coordination notice - planned procedure ({plan})"
        purpose = [
            f"On behalf of the policyholder, this draft requests review of the planned "
            f"procedures below for {claim.patient_name} under {terms.plan_name} "
            f"(pre-authorisation clause {clause}).",
            NO_DECISION,
        ]
        if role == "secondary":
            purpose.append(
                f"{plan} is the secondary payer: this letter also asks {plan} to coordinate "
                "benefits for the balance remaining after the primary payer's decision."
            )
        if required:
            request = [
                f"The policyholder requests review of {codes} for pre-authorisation under "
                f"clause {clause} of {terms.plan_name}, as estimated in "
                f"{claim.description or 'the provider estimate'}.",
                "Please advise whether further documentation is needed before a decision.",
                NO_DECISION,
            ]
        else:
            request = [
                f"No pre-authorisation requirement is configured for these codes under "
                f"{terms.plan_name}; this notice informs {plan} of the planned procedure and "
                "the other coverage so that benefits can be coordinated.",
            ]
        services_heading = "Requested procedures"
        clinical = [
            "The justification below is limited to the available records. The MRI / "
            "radiology findings quoted above and the procedures listed on the provider "
            "estimate are the only clinical evidence available.",
            "No treating-surgeon notes, examination findings or medical-necessity statement are "
            "present in the inputs; the treating provider must supply them.",
            "[Clinical justification - to be completed by the treating provider]",
        ]
        charges_heading = "Itemised estimated charges"
    else:
        kind = "reimbursement" if role == "primary" else "reimbursement_secondary"
        prefix = "reimbursement"
        if role == "primary":
            title = f"Reimbursement claim cover letter - completed care ({plan}, primary payer)"
        else:
            title = (
                f"Secondary coordination claim cover letter - completed care ({plan}, "
                "secondary payer)"
            )
        purpose = [
            f"This draft cover letter accompanies a reimbursement claim to {terms.plan_name} "
            f"for services already completed for {claim.patient_name} "
            f"({claim.description or 'provider invoice'}; last service date "
            f"{_date(claim.service_date)}).",
            "The care has already been provided, so this is a retrospective reimbursement "
            "claim, not a prospective authorisation.",
        ]
        if role == "secondary":
            purpose.append(
                f"{plan} is the secondary payer: the claim is for the balance remaining after "
                "the primary payer's settlement. The primary settlement statement must be "
                "attached before submission."
            )
        notes = _dedupe(
            [
                a.note
                for a in case.authorizations
                if a.claim_id == claim.claim_id and a.policy_id == payer.policy_id
            ]
        )
        request = [
            f"The policyholder requests review of this reimbursement claim under clause "
            f"{clause} of {terms.plan_name}.",
            "Retrospective authorisation: the synthetic policy terms configure no "
            "retrospective authorisation step for these completed services; the claim is "
            "assessed on the supporting documents listed below, which must be provided.",
            *notes,
            "No decision has been made on this claim, and payment is not guaranteed.",
        ]
        services_heading = "Services provided"
        clinical = [
            "Clinical information is limited to the documented reason for care quoted above. "
            "No treatment notes are present in the inputs; they are listed as required "
            "documents.",
        ]
        charges_heading = "Itemised charges"

    header = [
        ("Insurer", terms.insurer_name),
        ("Plan", terms.plan_name),
        ("Policy ID", payer.policy_id),
        ("Patient", claim.patient_name),
        ("Member ID", payer.member_id),
        (
            "Relationship to policyholder",
            f"{member.relationship} ({member.role.value})" if member else "not verified",
        ),
        ("Coordination status", f"{role.capitalize()} payer"),
        ("Claim reference", f"{claim.claim_id} ({claim.description})"),
        (
            "Service date",
            _date(claim.service_date) if not projected else "Planned - to be confirmed",
        ),
    ]
    sections: list[tuple[str, list[str]]] = [
        ("Purpose", purpose),
        (
            "Coordination of benefits and other insurance disclosure",
            _other_insurance(case, result, payer),
        ),
        ("Documented diagnosis", _diagnosis_section(case, result)),
    ]
    imaging = _imaging_findings(case, result)
    if imaging:
        sections.append(("Relevant MRI findings", imaging))
    sections += [
        (services_heading, _service_lines(case, result)),
        (charges_heading, ["See the itemised table below."]),
        ("Projected coordination of benefits (estimate)", cob),
        ("Clinical justification (limited to available evidence)", clinical),
        ("Authorisation request" if projected else "Claim request", request),
        ("Required supporting documents", [f"- [ ] {d}" for d in documents] or ["- None listed."]),
    ]
    missing = _missing_information(case, result, documents)
    sections += [
        ("Missing-information checklist", [f"- [ ] {m}" for m in missing]),
        (
            "For treating-provider and policyholder review",
            [f"- {p}" for p in PROVIDER_PLACEHOLDERS],
        ),
    ]
    return LetterContent(
        letter_id=f"{prefix}_{terms.insurer_id}_{claim.claim_id}",
        kind=kind,
        insurer_id=terms.insurer_id,
        insurer_name=terms.insurer_name,
        policy_id=payer.policy_id,
        member_id=payer.member_id,
        patient_name=claim.patient_name,
        coordination_role=role,
        claim_id=claim.claim_id,
        title=title,
        prepared_on=_date(case.generated_at),
        header=header,
        sections=sections,
        charge_table=table,
        amounts=amounts,
        missing_information=missing,
        required_documents=documents,
    )


def build_letter_contents(case: CaseResult) -> list[LetterContent]:
    """One letter per covering insurer per claim, in the selected scenario's payer order."""
    return [
        _letter(case, result, payer)
        for result in case.selected.claims
        for payer in sorted(result.payers, key=lambda p: p.rank)
    ]


# --- PDF rendering -------------------------------------------------------------------------

NAVY = colors.HexColor("#1F3A5F")
TEAL = colors.HexColor("#1B7F79")
DRAFT_RED = colors.HexColor("#9B1C1C")
LIGHT = colors.HexColor("#F2F5F8")


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    body = ParagraphStyle(
        "Body", parent=base["BodyText"], fontName="Helvetica", fontSize=9.5, leading=12.5
    )
    return {
        "body": body,
        "small": ParagraphStyle("Small", parent=body, fontSize=8.5, leading=11),
        "cell": ParagraphStyle("Cell", parent=body, fontSize=8.5, leading=10.5),
        "title": ParagraphStyle(
            "Title",
            parent=body,
            fontName="Helvetica-Bold",
            fontSize=14,
            leading=18,
            textColor=NAVY,
            spaceAfter=4,
        ),
        "heading": ParagraphStyle(
            "Heading",
            parent=body,
            fontName="Helvetica-Bold",
            fontSize=10.5,
            leading=14,
            textColor=TEAL,
            spaceBefore=8,
            spaceAfter=3,
        ),
        "draft": ParagraphStyle(
            "Draft",
            parent=body,
            fontName="Helvetica-Bold",
            fontSize=9.5,
            leading=12.5,
            textColor=DRAFT_RED,
            alignment=TA_CENTER,
        ),
    }


def _p(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(text), style)


class _NumberedCanvas(Canvas):
    """Adds "Page x of y" and the draft label to every page once the page count is known."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._saved: list[dict[str, Any]] = []

    def showPage(self) -> None:  # ReportLab API name
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        total = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            self._footer(total)
            super().showPage()
        super().save()

    def _footer(self, total: int) -> None:
        width, _ = A4
        self.setStrokeColor(NAVY)
        self.line(18 * mm, 15 * mm, width - 18 * mm, 15 * mm)
        self.setFont("Helvetica", 7.5)
        self.setFillColor(DRAFT_RED)
        self.drawString(18 * mm, 10 * mm, "DRAFT - SYNTHETIC RECORDS - REQUIRES VERIFICATION")
        self.setFillColor(colors.black)
        self.drawRightString(width - 18 * mm, 10 * mm, f"Page {self._pageNumber} of {total}")


def _section_flowables(paragraphs: list[str], styles: dict[str, ParagraphStyle]) -> list[Any]:
    out: list[Any] = []
    bullets: list[ListItem] = []

    def flush() -> None:
        if bullets:
            out.append(
                ListFlowable(
                    list(bullets),
                    bulletType="bullet",
                    start="-",
                    leftIndent=10,
                    bulletFontName="Helvetica",
                    bulletFontSize=8,
                )
            )
            bullets.clear()

    for text in paragraphs:
        if text.startswith("- "):
            bullets.append(ListItem(_p(text[2:], styles["body"]), leftIndent=10))
        else:
            flush()
            out.append(_p(text, styles["body"]))
    flush()
    return out


def _charge_table(rows: list[tuple[str, ...]], styles: dict[str, ParagraphStyle]) -> Table:
    data = [[_p(cell, styles["cell"]) for cell in row] for row in rows]
    widths = [12 * mm, 20 * mm, 62 * mm, 40 * mm, 40 * mm]
    table = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), LIGHT),
                ("LINEBELOW", (0, 0), (-1, 0), 0.8, NAVY),
                ("LINEABOVE", (0, -1), (-1, -1), 0.8, NAVY),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#B8C2CC")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ALIGN", (3, 0), (-1, -1), "RIGHT"),
            ]
        )
    )
    return table


def write_letter_pdf(content: LetterContent, path: Path) -> None:
    """Render one letter with ReportLab (built-in Helvetica, so currency is printed as INR)."""
    styles = _styles()
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=22 * mm,
        title=content.title,
        author="DuCO-Agent (draft generator)",
        subject=DRAFT_LABEL,
        invariant=1,
    )
    banner = Table([[_p(DRAFT_LABEL, styles["draft"])]], colWidths=[174 * mm])
    banner.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 1.2, DRAFT_RED),
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FDECEC")),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    header_rows = [
        [_p(label, styles["small"]), _p(value, styles["small"])] for label, value in content.header
    ]
    header_rows.append([_p("Prepared", styles["small"]), _p(content.prepared_on, styles["small"])])
    header_rows.append(
        [_p("Letter reference", styles["small"]), _p(content.letter_id, styles["small"])]
    )
    header = Table(header_rows, colWidths=[48 * mm, 126 * mm], hAlign="LEFT")
    header.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), LIGHT),
                ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#D5DCE3")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    desk = "pre-authorisation" if content.kind.startswith("preauth") else "claims"
    story: list[Any] = [
        _p(f"To: {content.insurer_name} - {desk} desk", styles["small"]),
        Spacer(1, 3 * mm),
        _p(content.title, styles["title"]),
        banner,
        Spacer(1, 4 * mm),
        header,
    ]
    for heading, paragraphs in content.sections:
        if heading.startswith("Itemised") and content.charge_table:
            body: list[Any] = [_charge_table(content.charge_table, styles)]
        else:
            body = _section_flowables(paragraphs, styles)
        # Keep each heading with its first block so headings never end a page.
        story.append(KeepTogether([_p(heading, styles["heading"]), *body[:1]]))
        story.extend(body[1:])
    story += [Spacer(1, 5 * mm), banner]
    doc.build(story, canvasmaker=_NumberedCanvas)


def render_letters(case: CaseResult, out_dir: Path) -> list[Artifact]:
    """Write every draft letter as PDF under ``out_dir`` and describe each artefact."""
    out_dir.mkdir(parents=True, exist_ok=True)
    artifacts = []
    for content in build_letter_contents(case):
        path = out_dir / f"{content.letter_id}.pdf"
        write_letter_pdf(content, path)
        data = path.read_bytes()
        artifacts.append(
            Artifact(
                name=path.name,
                kind="pdf",
                path=path,
                sha256=hashlib.sha256(data).hexdigest(),
                size_bytes=len(data),
                description=f"{content.title} - draft for {content.patient_name}, not submitted",
            )
        )
    return artifacts
