"""Shared builders for COB tests (synthetic reference configuration)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from duco_agent.domain.claims import Claim, ClaimLine, ClaimStatus
from duco_agent.domain.policy import BenefitCategory, BenefitState, PolicyTerms

ROOT = Path(__file__).resolve().parents[1]
A = "SYN-INS1-PLAN-A-0001"
B = "SYN-INS2-PLAN-B-0001"


def load_reference() -> tuple[dict[str, PolicyTerms], dict[str, BenefitState]]:
    policies, states = {}, {}
    for name in ("insurer1_plan_a.json", "insurer2_plan_b.json"):
        raw = json.loads((ROOT / "fixtures" / "policies" / name).read_text())
        terms = PolicyTerms.model_validate(raw["terms"])
        policies[terms.policy_id] = terms
        states[terms.policy_id] = BenefitState.model_validate(raw["balances"])
    return policies, states


def priya_pt() -> Claim:
    return Claim(
        claim_id="priya-pt",
        patient_name="Priya Sen",
        status=ClaimStatus.ACTUAL,
        service_date=date(2026, 11, 25),
        lines=(
            ClaimLine(
                line_id="1",
                description="PT evaluation",
                amount=Decimal("3000.00"),
                code="97161",
                category=BenefitCategory.OPD,
            ),
            ClaimLine(
                line_id="2",
                description="Therapeutic exercise (Oct)",
                amount=Decimal("15000.00"),
                code="97110",
                category=BenefitCategory.OPD,
            ),
            ClaimLine(
                line_id="3",
                description="Therapeutic exercise (Nov)",
                amount=Decimal("12000.00"),
                code="97110",
                category=BenefitCategory.OPD,
            ),
        ),
    )


def aarav_surgery() -> Claim:
    return Claim(
        claim_id="aarav-acl",
        patient_name="Aarav Sen",
        status=ClaimStatus.PROJECTED,
        service_date=None,
        lines=(
            ClaimLine(
                line_id="1",
                description="Arthroscopic ACL reconstruction",
                amount=Decimal("350000.00"),
                code="29888",
                category=BenefitCategory.IPD,
            ),
            ClaimLine(
                line_id="2",
                description="Arthroscopic meniscectomy",
                amount=Decimal("100000.00"),
                code="29881",
                category=BenefitCategory.IPD,
            ),
        ),
    )


def golden() -> dict:
    return json.loads((ROOT / "fixtures" / "expected" / "cob_golden.json").read_text())
