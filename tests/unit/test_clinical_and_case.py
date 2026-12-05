"""Unit tests: reference dataset, fact detection, coding rules and cross-document checks."""

from __future__ import annotations

import pytest
from helpers import lines

from duco_agent.clinical.coding import ClinicalCodingService
from duco_agent.clinical.facts import extract_facts
from duco_agent.clinical.reference import CodeSystem, load_reference
from duco_agent.extraction.parsers import parse_billing, parse_radiology, parse_user_query
from duco_agent.schemas.documents import (
    DocumentContent,
    DocumentExtraction,
    DocumentMetadata,
    DocumentType,
    FileKind,
)
from duco_agent.schemas.evidence import (
    ExtractionMethod,
    FindingCode,
    Provenance,
    ReviewStatus,
)
from duco_agent.validation.documents import validate_case

REF = load_reference()
CODER = ClinicalCodingService(REF)


def extraction(
    doc_id: str, doc_type: DocumentType, content: DocumentContent, sha: str | None = None
):
    return DocumentExtraction(
        metadata=DocumentMetadata(
            document_id=doc_id,
            original_filename=f"{doc_id}.bin",
            safe_filename=f"{doc_id}.bin",
            file_kind=FileKind.PNG,
            media_type="image/png",
            size_bytes=1,
            sha256=sha or doc_id.ljust(64, "0"),
        ),
        document_type=doc_type,
        content=content,
        primary_method=ExtractionMethod.OCR,
        confidence=0.95,
    )


def mri(patient: str = "Aarav Sen", *body: str, doc_id: str = "mri"):
    body = body or (
        "There is a complete tear of the anterior cruciate ligament.",
        "There is a tear of the medial meniscus.",
    )
    report = parse_radiology(
        lines(
            f"Patient Name: {patient}",
            "Study: MRI knee",
            "Findings:",
            *body,
            "Impression:",
            doc_id=doc_id,
        )
    )
    return extraction(doc_id, DocumentType.RADIOLOGY_REPORT, report)


def estimate(patient: str = "Aarav Sen", *rows: str, doc_id: str = "est"):
    rows = rows or (
        "CPT 29888 Arthroscopic ACL reconstruction 1 3,50,000.00",
        "CPT 29881 Arthroscopic meniscectomy 1 1,00,000.00",
    )
    doc = parse_billing(lines(f"Patient Name: {patient}", *rows, doc_id=doc_id), is_estimate=True)
    return extraction(doc_id, DocumentType.SURGICAL_ESTIMATE, doc)


def invoice(patient: str = "Priya Sen", doc_id: str = "inv", number: str = "SYN-1"):
    doc = parse_billing(
        lines(
            f"Patient Name: {patient}",
            f"Invoice No: {number}",
            "Referred For: Chronic back pain",
            "05-Oct-2026 Physical therapy evaluation 1 3,000.00 3,000.00",
            "07-Oct-2026 Therapeutic exercise session 5 3,000.00 15,000.00",
            "Total Charges: INR 18,000.00",
            doc_id=doc_id,
        ),
        is_estimate=False,
    )
    return extraction(doc_id, DocumentType.BILLING_INVOICE, doc)


def by_code(result, code: str):
    return [c for c in result.candidates if c.code == code]


def test_reference_dataset_is_versioned_with_sources() -> None:
    assert REF.label == "duco-clinical-reference@1.0.0"
    assert REF.systems[CodeSystem.ICD10].version == "2019"
    assert REF.systems[CodeSystem.ICD10].verified_on == "2026-12-04"
    assert REF.systems[CodeSystem.CPT].verified_on is None  # honest: not verified vs AMA set
    assert REF.lookup(CodeSystem.CPT, "29888").kind == "procedure"
    assert REF.lookup(CodeSystem.CPT, "00000") is None


def test_reference_search_ranks_phrase_matches() -> None:
    ranked = REF.search("Arthroscopic ACL reconstruction", system=CodeSystem.CPT)
    assert ranked[0][0].code == "29888"
    assert ranked[0][1] == 1.0
    assert REF.search("dental cleaning") == []


def test_facts_only_from_documented_positive_findings() -> None:
    facts = extract_facts(mri())
    assert {(f.concept, tuple(sorted(f.qualifiers.items()))) for f in facts} == {
        ("acl_tear", (("extent", "complete"),)),
        ("meniscus_tear", (("compartment", "medial"),)),
    }
    negated = extract_facts(mri("Aarav Sen", "The anterior cruciate ligament is intact, no tear."))
    assert negated == []


def test_explicit_codes_validated_and_supported_by_report() -> None:
    result = CODER.code_case([estimate(), mri()])
    for code in ("29888", "29881"):
        (cand,) = by_code(result, code)
        assert cand.provenance is Provenance.EXTRACTED
        assert cand.review_status is ReviewStatus.NOT_REQUIRED
        assert cand.in_reference
    codes = {f.code for f in result.findings}
    assert FindingCode.UNSUPPORTED_PROCEDURE_EVIDENCE not in codes
    assert FindingCode.MISSING_CLINICAL_INFORMATION in codes  # laterality not stated


def test_diagnosis_candidates_need_review_and_report_missing_specificity() -> None:
    result = CODER.code_case([mri()])
    assert {c.code for c in result.candidates} == {"S83.2", "S83.5", "S83.7"}
    for cand in result.candidates:
        assert cand.provenance is Provenance.INFERRED
        assert cand.review_status is ReviewStatus.NEEDS_REVIEW
        assert any("Laterality" in m for m in cand.missing_information)
        assert any("acuity" in m for m in cand.missing_information)
    (combo,) = by_code(result, "S83.7")
    assert any("S83.7" in m for m in combo.missing_information)


def test_unsupported_printed_code_is_rejected() -> None:
    result = CODER.code_case(
        [estimate("Aarav Sen", "CPT 27447 Total knee replacement 1 5,00,000.00")]
    )
    (cand,) = by_code(result, "27447")
    assert cand.review_status is ReviewStatus.REJECTED
    assert not cand.in_reference
    assert FindingCode.UNSUPPORTED_CODE in {f.code for f in result.findings}


def test_code_description_mismatch_flagged() -> None:
    result = CODER.code_case(
        [estimate("Aarav Sen", "CPT 29888 Arthroscopic meniscectomy 1 1,00,000.00"), mri()]
    )
    assert FindingCode.CODE_DESCRIPTION_MISMATCH in {f.code for f in result.findings}
    assert by_code(result, "29888")[0].review_status is ReviewStatus.NEEDS_REVIEW


def test_procedure_without_supporting_report_flagged() -> None:
    result = CODER.code_case([estimate()])
    flagged = [f for f in result.findings if f.code is FindingCode.UNSUPPORTED_PROCEDURE_EVIDENCE]
    assert len(flagged) == 2


def test_report_for_other_patient_does_not_support_procedure() -> None:
    result = CODER.code_case([estimate("Aarav Sen"), mri("Rohan Mehta")])
    assert FindingCode.UNSUPPORTED_PROCEDURE_EVIDENCE in {f.code for f in result.findings}


def test_both_meniscus_compartments_suggest_29880() -> None:
    result = CODER.code_case(
        [
            estimate(),
            mri(
                "Aarav Sen",
                "There is a tear of the medial meniscus. ",
                "There is a tear of the lateral meniscus.",
            ),
        ]
    )
    assert any("29880" in f.message for f in result.findings)


def test_pt_codes_inferred_never_confirmed() -> None:
    result = CODER.code_case([invoice()])
    (evaluation,) = by_code(result, "97161")
    assert evaluation.provenance is Provenance.INFERRED
    assert evaluation.review_status is ReviewStatus.NEEDS_REVIEW
    assert set(evaluation.alternatives) == {"97162", "97163"}
    assert any("complexity" in m for m in evaluation.missing_information)
    (exercise,) = by_code(result, "97110")
    assert any("minutes" in m for m in exercise.missing_information)
    (back,) = by_code(result, "M54.9")
    assert back.review_status is ReviewStatus.NEEDS_REVIEW
    assert not by_code(result, "M54.5")  # low back region not documented


def test_case_identity_mismatch_and_unknown_patient() -> None:
    findings = validate_case(
        [estimate("Aarav Sen"), mri("Rohan Mehta")], known_members=["Priya Sen", "Aarav Sen"]
    )
    codes = [f.code for f in findings]
    assert FindingCode.PATIENT_IDENTITY_MISMATCH in codes
    assert FindingCode.UNKNOWN_PATIENT in codes


def test_case_duplicate_documents() -> None:
    a = invoice(doc_id="a", number="SYN-9")
    b = invoice(doc_id="b", number="SYN-9")
    c = extraction("c", a.document_type, a.content, sha=a.metadata.sha256)
    codes = [f.code for f in validate_case([a, b, c])]
    assert codes.count(FindingCode.DUPLICATE_DOCUMENT) >= 2


def test_case_missing_documents_for_requests() -> None:
    from duco_agent.synthetic.documents import USER_QUERY_TEXT

    query = extraction("q", DocumentType.USER_QUERY, parse_user_query(lines(USER_QUERY_TEXT)))
    findings = validate_case([query])
    missing = [f for f in findings if f.code is FindingCode.MISSING_DOCUMENT]
    assert len(missing) == 2
    assert validate_case([query, estimate(), mri(), invoice()]) == []


@pytest.mark.parametrize("known", [(), ("Priya Sen", "Aarav Sen")])
def test_clean_case_has_no_findings(known) -> None:
    assert validate_case([estimate(), mri(), invoice()], known_members=known) == []


def test_restated_finding_kept_once_with_most_specific_qualifiers() -> None:
    facts = extract_facts(
        mri(
            "Aarav Sen",
            "There is a tear of the anterior cruciate ligament.",
            "Complete tear of the anterior cruciate ligament.",
        )
    )
    acl = [f for f in facts if f.concept == "acl_tear"]
    assert [f.qualifiers for f in acl] == [{"extent": "complete"}]
