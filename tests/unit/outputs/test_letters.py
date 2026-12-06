"""Draft insurer letters: content from the canonical case, no fabrication, PDF text checks.

Golden amounts are the brief's worked COB figures for the best permitted order (both
claims: Plan B primary, Plan A secondary), derived independently in tests/unit/cob.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest
from case_helpers import reference_case

from duco_agent.domain.scenarios import PriorityMode
from duco_agent.outputs.letters import (
    DRAFT_LABEL,
    LetterContent,
    build_letter_contents,
    render_letters,
)
from duco_agent.outputs.summary import inr
from duco_agent.schemas.case import CaseResult

PLAN_A = "SYN-INS1-PLAN-A-0001"
PLAN_B = "SYN-INS2-PLAN-B-0001"


def _pdf_text(path: Path) -> str:
    with pymupdf.open(path) as doc:
        raw = "".join(page.get_text() for page in doc)
    return " ".join(raw.split())  # normalise line wraps so phrases can be matched


@pytest.fixture(scope="module")
def case() -> CaseResult:
    return reference_case()


@pytest.fixture(scope="module")
def contents(case: CaseResult) -> dict[str, LetterContent]:
    return {c.letter_id: c for c in build_letter_contents(case)}


@pytest.fixture(scope="module")
def rendered(case: CaseResult, tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    out_dir = tmp_path_factory.mktemp("letters")
    artifacts = render_letters(case, out_dir)
    return {a.name.removesuffix(".pdf"): _pdf_text(a.path) for a in artifacts}


def test_four_letters_two_claims_by_two_insurers(contents: dict[str, LetterContent]) -> None:
    assert set(contents) == {
        "preauth_insurer2_claim-est",
        "preauth_insurer1_claim-est",
        "reimbursement_insurer2_claim-inv",
        "reimbursement_insurer1_claim-inv",
    }
    kinds = {c.letter_id: (c.kind, c.coordination_role) for c in contents.values()}
    assert kinds["preauth_insurer2_claim-est"] == ("preauthorization", "primary")
    assert kinds["preauth_insurer1_claim-est"] == ("preauthorization_secondary", "secondary")
    assert kinds["reimbursement_insurer2_claim-inv"] == ("reimbursement", "primary")
    assert kinds["reimbursement_insurer1_claim-inv"] == ("reimbursement_secondary", "secondary")


def test_artifacts_are_valid_pdfs(case: CaseResult, tmp_path: Path) -> None:
    artifacts = render_letters(case, tmp_path)
    assert len(artifacts) == 4
    for artifact in artifacts:
        data = artifact.path.read_bytes()
        assert data.startswith(b"%PDF")
        assert artifact.kind == "pdf"
        assert artifact.size_bytes == len(data)
        assert len(artifact.sha256) == 64


def test_every_letter_amount_equals_the_case_and_is_printed(
    case: CaseResult, contents: dict[str, LetterContent], rendered: dict[str, str]
) -> None:
    for content in contents.values():
        result = case.selected.claim(content.claim_id)
        assert content.amounts["Projected patient share"] == result.patient_responsibility
        for payer in result.payers:
            plan = case.policies[payer.policy_id].terms.plan_name.split(" - ")[0]
            role = "primary" if payer.rank == 1 else "secondary"
            key = f"Projected payment by {plan} ({role})"
            assert content.amounts[key] == result.paid_by(payer.policy_id)
        for line in result.claim.lines:
            charge = next(
                v
                for k, v in content.amounts.items()
                if k.startswith(f"Line {line.line_id} ") and "charge" in k
            )
            assert charge == line.amount
        text = rendered[content.letter_id]
        for label, amount in content.amounts.items():
            assert isinstance(amount, Decimal)
            assert inr(amount) in text, f"{content.letter_id}: {label} {inr(amount)} missing"


def test_golden_amounts_printed_independently(rendered: dict[str, str]) -> None:
    for letter in ("preauth_insurer2_claim-est", "preauth_insurer1_claim-est"):
        text = rendered[letter]
        assert "Projected payment by Plan B (primary)" in text
        assert "INR 3,34,000" in text
        assert "INR 95,400" in text
        assert "INR 20,600" in text
        assert "INR 4,50,000" in text
    for letter in ("reimbursement_insurer2_claim-inv", "reimbursement_insurer1_claim-inv"):
        text = rendered[letter]
        assert "INR 16,000" in text
        assert "INR 8,100" in text
        assert "INR 5,900" in text
        assert "INR 30,000" in text


def test_draft_label_identifiers_and_codes(rendered: dict[str, str]) -> None:
    for letter_id, text in rendered.items():
        assert DRAFT_LABEL in text
        assert "SYNTHETIC" in text
        assert PLAN_A in text and PLAN_B in text  # own policy plus other-insurance disclosure
        if letter_id.endswith("claim-est"):
            assert "Aarav Sen" in text
            assert "CPT 29888" in text and "CPT 29881" in text
            assert "Complete ACL tear. Medial meniscus tear." in text  # MRI evidence quote
        else:
            assert "Priya Sen" in text


def test_no_approval_claims_or_fabricated_signatures(rendered: dict[str, str]) -> None:
    for text in rendered.values():
        lowered = text.lower()
        assert not re.search(r"\bapproved\b", lowered)
        assert "guaranteed approval" not in lowered
        assert "approval guaranteed" not in lowered
        assert "approval is not guaranteed" in lowered or "not guaranteed" in lowered
        assert "[Signature - provider to sign after review]" in text
        assert "[Treating surgeon name - to be completed by provider]" in text


def test_laterality_missing_and_never_assumed(
    contents: dict[str, LetterContent], rendered: dict[str, str]
) -> None:
    for letter_id in ("preauth_insurer2_claim-est", "preauth_insurer1_claim-est"):
        assert any("Laterality" in m for m in contents[letter_id].missing_information)
        assert "side not stated" in rendered[letter_id]
        assert "Planned procedure date: To be confirmed" in rendered[letter_id]
    for text in rendered.values():
        assert not re.search(r"\b(left|right)\s+(knee|side|leg)\b", text, re.IGNORECASE)


def test_inferred_codes_labelled_as_candidates(rendered: dict[str, str]) -> None:
    surgery = rendered["preauth_insurer2_claim-est"]
    assert "Candidate ICD-10 (WHO 2019) S83.5" in surgery
    assert "code printed on the source document (extracted)" in surgery
    physio = rendered["reimbursement_insurer2_claim-inv"]
    assert "Candidate CPT 97161" in physio
    assert "needs review" in physio


def test_reimbursement_letters_are_not_preauthorisation_requests(
    rendered: dict[str, str],
) -> None:
    for letter_id in ("reimbursement_insurer2_claim-inv", "reimbursement_insurer1_claim-inv"):
        lowered = rendered[letter_id].lower()
        assert "pre-authorisation request" not in lowered
        assert "pre-authorization request" not in lowered
        assert "retrospective" in lowered
        assert "treatment notes with session dates" in lowered  # documentation checklist
    assert "settlement statement must be attached" in rendered["reimbursement_insurer1_claim-inv"]


def test_preauth_contains_required_sections(rendered: dict[str, str]) -> None:
    text = rendered["preauth_insurer1_claim-est"]
    for heading in (
        "Coordination of benefits and other insurance disclosure",
        "Documented diagnosis",
        "Relevant MRI findings",
        "Requested procedures",
        "Itemised estimated charges",
        "Authorisation request",
        "Required supporting documents",
        "Missing-information checklist",
        "For treating-provider and policyholder review",
    ):
        assert heading in text
    assert "requests review of CPT 29888 and CPT 29881" in text
    assert "secondary coverage coordination" in text.lower()
    assert "Page 1 of" in text


def test_employee_first_mode_makes_plan_a_primary_for_priya() -> None:
    letters = build_letter_contents(reference_case(PriorityMode.EMPLOYEE_FIRST))
    priya = {c.coordination_role: c for c in letters if c.claim_id == "claim-inv"}
    assert priya["primary"].policy_id == PLAN_A
    assert priya["primary"].kind == "reimbursement"
    assert priya["secondary"].policy_id == PLAN_B
    assert any(
        "Employee-first mock rule (A-003)" in p for _, ps in priya["primary"].sections for p in ps
    )
    # Baseline golden figures for Priya: Plan A INR 20,000, Plan B INR 0, patient INR 10,000.
    amounts = priya["primary"].amounts
    assert amounts["Projected payment by Plan A (primary)"] == Decimal("20000.00")
    assert amounts["Projected payment by Plan B (secondary)"] == Decimal("0.00")
    assert amounts["Projected patient share"] == Decimal("10000.00")
