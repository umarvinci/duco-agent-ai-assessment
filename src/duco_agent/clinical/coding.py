"""Clinical coding: explicit code validation, candidate inference and evidence checks.

Rules:
- Codes printed on a document are EXTRACTED and validated against the reference dataset.
- Codes derived from descriptions or findings are INFERRED candidates that always need
  review; this module never confirms a code on its own.
- Specificity the sources do not state (laterality, acuity, evaluation complexity, timed
  minutes, back region) is reported as missing information, never assumed.
- CPT codes are mock insurer billing identifiers for this assessment (A-012); diagnoses use
  WHO ICD-10 2019 categories (A-013); unstated PT details are provisional (A-015).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict

from duco_agent.clinical.facts import ClinicalFact, extract_facts
from duco_agent.clinical.reference import CodeSystem, ReferenceCode, ReferenceDataset
from duco_agent.extraction.text import normalise
from duco_agent.schemas.documents import (
    BillingDocument,
    DocumentExtraction,
    LineItem,
    RadiologyReport,
)
from duco_agent.schemas.evidence import (
    EvidenceRef,
    FindingCode,
    Provenance,
    ReviewStatus,
    RouteHint,
    Severity,
    ValidationFinding,
)

MISSING_INFORMATION = {
    "evaluation_complexity": (
        "Evaluation complexity (history, examination, clinical presentation and decision "
        "making) is not documented, so 97161/97162/97163 cannot be distinguished."
    ),
    "timed_minutes_or_units": (
        "Treatment minutes per session are not documented; billable 15-minute units cannot "
        "be derived from the session count."
    ),
    "acuity_current_vs_old": (
        "Injury date/acuity is not documented; WHO ICD-10 separates current tears (S83.-) "
        "from old tears (M23.-)."
    ),
    "coder_confirmation_of_combination_rule": (
        "WHO ICD-10 classifies meniscus injury combined with cruciate ligament injury to "
        "S83.7; a coder must confirm whether S83.7 or separate S83.2/S83.5 codes apply."
    ),
    "back_region_if_known": (
        "The back region is not documented; a more specific M54.x category (e.g. M54.5 low "
        "back pain) needs the region."
    ),
    "back_region_documented_as_low_back": "The low back region must be documented.",
    "laterality": "Laterality (left/right) is not stated in the source documents.",
}

_CPT_NOTE = "CPT is used as a mock insurer billing identifier in this synthetic assessment."
_CODE_PATTERN = re.compile(r"^CPT\s+(\d{5})$")


class CodeCandidate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    system: CodeSystem
    code: str
    title: str
    kind: Literal["diagnosis", "procedure"]
    patient_name: str | None
    document_id: str
    line_number: int | None = None
    provenance: Provenance
    confidence: float
    review_status: ReviewStatus
    in_reference: bool
    reference_version: str
    system_version: str
    rationale: str
    evidence: tuple[EvidenceRef, ...] = ()
    missing_information: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()


class CodingResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    reference_version: str
    facts: tuple[ClinicalFact, ...]
    candidates: tuple[CodeCandidate, ...]
    findings: tuple[ValidationFinding, ...]

    def for_patient(self, name: str) -> tuple[CodeCandidate, ...]:
        key = normalise(name)
        return tuple(c for c in self.candidates if normalise(c.patient_name or "") == key)


def _missing(keys: Sequence[str]) -> tuple[str, ...]:
    return tuple(MISSING_INFORMATION.get(k, k.replace("_", " ")) for k in keys)


class ClinicalCodingService:
    def __init__(self, reference: ReferenceDataset) -> None:
        self._ref = reference

    def lookup(self, system: CodeSystem, code: str) -> ReferenceCode | None:
        """Tool: exact lookup in the versioned reference dataset."""
        return self._ref.lookup(system, code)

    def search(self, description: str, system: CodeSystem | None = None):
        """Tool: description-to-code candidates ranked by match score."""
        return self._ref.search(description, system=system)

    def code_case(self, extractions: Sequence[DocumentExtraction]) -> CodingResult:
        facts: list[ClinicalFact] = []
        laterality_known: dict[str, bool] = {}
        for ex in extractions:
            facts += extract_facts(ex)
            if isinstance(ex.content, RadiologyReport) and ex.content.patient_name:
                key = normalise(ex.content.patient_name.value)
                laterality_known[key] = laterality_known.get(key, False) or bool(
                    ex.content.laterality
                )
        candidates: list[CodeCandidate] = []
        findings: list[ValidationFinding] = []
        for ex in extractions:
            if isinstance(ex.content, BillingDocument):
                patient = ex.content.patient_name.value if ex.content.patient_name else None
                for item in ex.content.line_items:
                    c, f = self._code_line(item, patient, ex.metadata.document_id)
                    candidates += c
                    findings += f
        dx, dx_findings = self._diagnoses(facts, laterality_known)
        candidates += dx
        findings += dx_findings
        findings += self._procedure_support(candidates, facts)
        return CodingResult(
            reference_version=self._ref.label,
            facts=tuple(facts),
            candidates=tuple(candidates),
            findings=tuple(findings),
        )

    # -- procedures ---------------------------------------------------------------------

    def _candidate(self, ref: ReferenceCode, **kw) -> CodeCandidate:
        return CodeCandidate(
            system=ref.system,
            code=ref.code,
            title=ref.title,
            kind=ref.kind,
            in_reference=True,
            reference_version=self._ref.label,
            system_version=self._ref.systems[ref.system].version,
            alternatives=ref.alternatives,
            **kw,
        )

    def _code_line(
        self, item: LineItem, patient: str | None, doc_id: str
    ) -> tuple[list[CodeCandidate], list[ValidationFinding]]:
        out: list[CodeCandidate] = []
        findings: list[ValidationFinding] = []
        description = item.description.value
        evidence = item.description.evidence
        for printed in item.explicit_codes:
            match = _CODE_PATTERN.match(printed.value)
            code = match.group(1) if match else printed.value
            ref = self._ref.lookup(CodeSystem.CPT, code)
            if ref is None:
                out.append(
                    CodeCandidate(
                        system=CodeSystem.CPT,
                        code=code,
                        title="(not in reference dataset)",
                        kind="procedure",
                        patient_name=patient,
                        document_id=doc_id,
                        line_number=item.line_number,
                        provenance=Provenance.EXTRACTED,
                        confidence=printed.confidence,
                        review_status=ReviewStatus.REJECTED,
                        in_reference=False,
                        reference_version=self._ref.label,
                        system_version=self._ref.systems[CodeSystem.CPT].version,
                        rationale=f"Printed code {code} is not in {self._ref.label}.",
                        evidence=printed.evidence,
                    )
                )
                findings.append(
                    ValidationFinding(
                        code=FindingCode.UNSUPPORTED_CODE,
                        severity=Severity.ERROR,
                        message=f"CPT {code} on line {item.line_number} ('{description}') is "
                        f"not in reference dataset {self._ref.label}",
                        route_to=RouteHint.CLINICAL_REVIEW,
                        document_ids=(doc_id,),
                        field=f"line_items[{item.line_number}].explicit_codes",
                        correction="Confirm the procedure code with the provider or insurer.",
                    )
                )
                continue
            matches = {c.code for c, _ in self._ref.search(description, system=CodeSystem.CPT)}
            consistent = ref.code in matches or bool(matches & set(ref.alternatives))
            needs_review = not consistent or bool(ref.requires_documentation)
            out.append(
                self._candidate(
                    ref,
                    patient_name=patient,
                    document_id=doc_id,
                    line_number=item.line_number,
                    provenance=Provenance.EXTRACTED,
                    confidence=round(min(printed.confidence, 0.95), 4),
                    review_status=(
                        ReviewStatus.NEEDS_REVIEW if needs_review else ReviewStatus.NOT_REQUIRED
                    ),
                    rationale=(
                        f"Printed on the document; description '{description}' "
                        f"{'matches' if consistent else 'does NOT match'} the reference entry. "
                        f"{_CPT_NOTE}"
                    ),
                    evidence=printed.evidence,
                    missing_information=_missing(ref.requires_documentation),
                )
            )
            if not consistent:
                findings.append(
                    ValidationFinding(
                        code=FindingCode.CODE_DESCRIPTION_MISMATCH,
                        severity=Severity.WARNING,
                        message=f"CPT {code} does not match the description '{description}'",
                        route_to=RouteHint.CLINICAL_REVIEW,
                        document_ids=(doc_id,),
                        field=f"line_items[{item.line_number}].explicit_codes",
                        correction="Verify the code against the documented procedure.",
                    )
                )
        if item.explicit_codes:
            return out, findings
        ranked = [
            (c, s) for c, s in self._ref.search(description, system=CodeSystem.CPT) if c.match_terms
        ]
        if not ranked:
            findings.append(
                ValidationFinding(
                    code=FindingCode.MISSING_CLINICAL_INFORMATION,
                    severity=Severity.WARNING,
                    message=f"No reference code candidate for line {item.line_number} "
                    f"('{description}')",
                    route_to=RouteHint.CLINICAL_REVIEW,
                    document_ids=(doc_id,),
                    field=f"line_items[{item.line_number}]",
                    correction="A coder must assign the service code.",
                )
            )
            return out, findings
        ref, score = ranked[0]
        missing = list(ref.requires_documentation)
        rationale = f"Description '{description}' matches reference terms (score {score})."
        if ref.timed_unit_minutes and item.quantity is not None:
            rationale += (
                f" {item.quantity.value} session(s) billed; units depend on minutes "
                f"({ref.timed_unit_minutes}-minute units)."
            )
        out.append(
            self._candidate(
                ref,
                patient_name=patient,
                document_id=doc_id,
                line_number=item.line_number,
                provenance=Provenance.INFERRED,
                confidence=round(min(item.description.confidence, 0.5 + 0.3 * score), 4),
                review_status=ReviewStatus.NEEDS_REVIEW,
                rationale=f"{rationale} Candidate only; requires confirmation. {_CPT_NOTE}",
                evidence=evidence,
                missing_information=_missing(missing),
            )
        )
        findings.append(
            ValidationFinding(
                code=FindingCode.CODE_REQUIRES_REVIEW,
                severity=Severity.INFO,
                message=f"Inferred candidate CPT {ref.code} for line {item.line_number} "
                f"('{description}') requires confirmation",
                route_to=RouteHint.CLINICAL_REVIEW,
                document_ids=(doc_id,),
                field=f"line_items[{item.line_number}]",
                correction="; ".join(_missing(missing)) or None,
            )
        )
        return out, findings

    # -- diagnoses ----------------------------------------------------------------------

    def _diagnoses(
        self, facts: Sequence[ClinicalFact], laterality_known: dict[str, bool]
    ) -> tuple[list[CodeCandidate], list[ValidationFinding]]:
        out: list[CodeCandidate] = []
        findings: list[ValidationFinding] = []
        by_patient: dict[str, list[ClinicalFact]] = {}
        for fact in facts:
            by_patient.setdefault(normalise(fact.patient_name or ""), []).append(fact)
        for key, patient_facts in by_patient.items():
            concepts = {f.concept for f in patient_facts}
            knee = bool(concepts & {"acl_tear", "meniscus_tear"})
            for ref in self._ref.codes:
                if ref.kind != "diagnosis":
                    continue
                needed = {c for concept in ref.concepts for c in concept.split("+")}
                if not needed <= concepts or not any(
                    "+" in c or c in concepts for c in ref.concepts
                ):
                    continue
                supporting = [f for f in patient_facts if f.concept in needed]
                missing = list(ref.requires_documentation)
                if (
                    knee
                    and needed & {"acl_tear", "meniscus_tear"}
                    and not laterality_known.get(key)
                ):
                    missing.append("laterality")
                combination = len(needed) > 1
                out.append(
                    self._candidate(
                        ref,
                        patient_name=supporting[0].patient_name,
                        document_id=supporting[0].evidence[0].document_id
                        if supporting[0].evidence
                        else "",
                        provenance=Provenance.INFERRED,
                        confidence=round(
                            min(min(f.confidence for f in supporting), 0.6 if combination else 0.7),
                            4,
                        ),
                        review_status=ReviewStatus.NEEDS_REVIEW,
                        rationale=(
                            "Documented findings: "
                            + "; ".join(f.label for f in supporting)
                            + (". WHO ICD-10 combination category." if combination else ".")
                            + " Candidate only; requires coder confirmation."
                        ),
                        evidence=tuple(e for f in supporting for e in f.evidence),
                        missing_information=_missing(missing),
                    )
                )
            if knee and not laterality_known.get(key):
                findings.append(
                    ValidationFinding(
                        code=FindingCode.MISSING_CLINICAL_INFORMATION,
                        severity=Severity.WARNING,
                        message=f"Laterality of the knee injury is not documented for "
                        f"{patient_facts[0].patient_name}",
                        route_to=RouteHint.CLINICAL_REVIEW,
                        document_ids=tuple(
                            {e.document_id for f in patient_facts for e in f.evidence}
                        ),
                        field="laterality",
                        correction="Obtain laterality from the treating provider; do not assume.",
                    )
                )
        return out, findings

    # -- cross checks -------------------------------------------------------------------

    def _procedure_support(
        self, candidates: Sequence[CodeCandidate], facts: Sequence[ClinicalFact]
    ) -> list[ValidationFinding]:
        findings = []
        for cand in candidates:
            if cand.kind != "procedure" or not cand.in_reference:
                continue
            ref = self._ref.lookup(cand.system, cand.code)
            if ref is None or not ref.supported_by_concepts:
                continue
            patient = normalise(cand.patient_name or "")
            patient_facts = [f for f in facts if normalise(f.patient_name or "") == patient]
            if not {f.concept for f in patient_facts} & set(ref.supported_by_concepts):
                findings.append(
                    ValidationFinding(
                        code=FindingCode.UNSUPPORTED_PROCEDURE_EVIDENCE,
                        severity=Severity.WARNING,
                        message=f"No documented finding for {cand.patient_name} supports "
                        f"CPT {cand.code} ({ref.title})",
                        route_to=RouteHint.CLINICAL_REVIEW,
                        document_ids=(cand.document_id,),
                        correction="Attach the clinical report that documents the indication.",
                    )
                )
            compartments = {
                f.qualifiers.get("compartment")
                for f in patient_facts
                if f.concept == "meniscus_tear"
            }
            if cand.code == "29881" and len(compartments - {None}) > 1:
                findings.append(
                    ValidationFinding(
                        code=FindingCode.CODE_DESCRIPTION_MISMATCH,
                        severity=Severity.WARNING,
                        message="Both medial and lateral meniscus tears are documented; CPT "
                        "29881 covers one compartment (29880 covers both)",
                        route_to=RouteHint.CLINICAL_REVIEW,
                        document_ids=(cand.document_id,),
                        correction="Confirm the planned meniscal procedure with the surgeon.",
                    )
                )
        return findings
