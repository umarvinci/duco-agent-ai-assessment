"""Synthetic mock insurer services (FastAPI), one independent app per insurer.

The apps serve policy *data* (terms, balances, configured rules) and run the shared
deterministic domain engine for simulations; they never hardcode final answers, never
mutate balances and never contact a real insurer (A-001, A-016). A ``FaultPlan`` injects
deterministic failures (503, 504, malformed JSON, unavailable policy, stale balances,
latency) so client retries and agent recovery can be exercised offline.

Run one service with uvicorn (docker compose)::

    uvicorn duco_agent.insurance.api:insurer1_app --factory
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response

from duco_agent.domain.adjudication import CoverageError, adjudicate_payer, exclusion_reason
from duco_agent.domain.authorization import authorization_rules
from duco_agent.domain.claims import Claim, ClaimLine, ClaimStatus
from duco_agent.domain.money import ZERO
from duco_agent.domain.policy import BenefitCategory, BenefitState, PolicyTerms, annual_reset
from duco_agent.insurance.models import (
    ClaimSimulationRequest,
    ClaimSimulationResponse,
    CoverageLineDecision,
    CoverageRequest,
    CoverageResponse,
    FaultPlan,
    InsurerData,
    MemberVerification,
    MemberVerificationRequest,
    PreauthResponse,
)

CORRELATION_HEADER = "X-Correlation-ID"
POLICY_DIR = Path(
    os.environ.get("DUCO_POLICY_DIR") or Path(__file__).resolve().parents[3] / "fixtures/policies"
)
REFERENCE_FIXTURES = {"insurer1": "insurer1_plan_a.json", "insurer2": "insurer2_plan_b.json"}
MALFORMED_BODY = b'{"synthetic": "truncated response", "policy_id": '

_TAGS = [
    {"name": "health", "description": "Service liveness."},
    {"name": "members", "description": "Member verification."},
    {"name": "policies", "description": "Policy retrieval and benefit balances."},
    {"name": "coverage", "description": "Coverage and clinical code eligibility."},
    {"name": "preauthorization", "description": "Configured pre-authorisation requirements."},
    {
        "name": "claims",
        "description": "Non-binding claim simulation and secondary claim coordination.",
    },
]


def load_insurer_data(path: Path) -> InsurerData:
    """Load one synthetic insurer fixture (JSON with ``terms`` and ``balances``).

    Other top-level keys (such as the fixture's ``_comment`` provenance note) are ignored.
    """
    raw = json.loads(path.read_text(encoding="utf-8"))
    return InsurerData.model_validate({"terms": raw["terms"], "balances": raw["balances"]})


class _FaultInjector:
    """Thread-safe, per-app fault counter; the order of faults is fixed by the plan."""

    def __init__(self, plan: FaultPlan) -> None:
        self.plan = plan
        self.log: list[str] = []
        self._lock = threading.Lock()
        self._requests = 0
        self._stale_pending = plan.stale_balances_once

    def record(self, entry: str) -> None:
        with self._lock:
            self.log.append(entry)

    def next_fault(self, label: str) -> int | None:
        """HTTP status to inject for the next ``/v1`` request (200 = malformed body)."""
        plan = self.plan
        with self._lock:
            self._requests += 1
            n = self._requests
            if n <= plan.transient_failures:
                fault, status = "transient_failure", 503
            elif n <= plan.transient_failures + plan.timeouts:
                fault, status = "timeout", 504
            elif n <= plan.transient_failures + plan.timeouts + plan.malformed:
                fault, status = "malformed", 200
            else:
                return None
            self.log.append(f"{fault} #{n} {label} -> {status}")
            return status

    def take_stale(self) -> bool:
        with self._lock:
            stale, self._stale_pending = self._stale_pending, False
            return stale


def _covered_clause(terms: PolicyTerms, category: BenefitCategory) -> str:
    """Benefit clause under which a covered line is payable."""
    if category is BenefitCategory.OPD:
        return terms.clauses.opd_sublimit
    return terms.clauses.sum_insured


def create_insurer_app(data: InsurerData, faults: FaultPlan | None = None) -> FastAPI:
    """Build one independent mock insurer service over ``data`` (never mutated)."""
    terms = data.terms
    injector = _FaultInjector(faults or FaultPlan())
    app = FastAPI(
        title=f"{terms.insurer_name.removesuffix(' (synthetic)')} (synthetic) mock API",
        version="1.0.0",
        description=(
            "SYNTHETIC, NON-BINDING mock insurer service for an assessment. It serves "
            "configured synthetic policy data and runs a deterministic simulation engine. "
            "It is not a real insurer, product or API; simulations are estimates, not "
            "approvals or guarantees of payment."
        ),
        openapi_tags=_TAGS,
    )
    app.state.insurer_data = data
    app.state.fault_plan = injector.plan
    app.state.fault_log = injector.log

    @app.middleware("http")
    async def _faults_and_correlation(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response: Response | None = None
        if request.url.path.startswith("/v1/"):
            if injector.plan.delay_seconds:
                await asyncio.sleep(injector.plan.delay_seconds)
            status = injector.next_fault(f"{request.method} {request.url.path}")
            if status == 200:
                response = Response(MALFORMED_BODY, media_type="application/json")
            elif status is not None:
                detail = "service temporarily unavailable" if status == 503 else "gateway timeout"
                response = Response(
                    f'{{"detail": "{detail} (simulated)"}}',
                    status_code=status,
                    media_type="application/json",
                )
        if response is None:
            response = await call_next(request)
        if correlation_id := request.headers.get(CORRELATION_HEADER):
            response.headers[CORRELATION_HEADER] = correlation_id
        return response

    def policy_for(policy_id: str, label: str) -> PolicyTerms:
        if policy_id in injector.plan.unavailable_policies:
            injector.record(f"unavailable_policy {label} -> 404")
            raise HTTPException(status_code=404, detail="policy unavailable")
        if policy_id != terms.policy_id:
            raise HTTPException(status_code=404, detail="unknown policy")
        return terms

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str | bool]:
        return {"status": "ok", "insurer_id": terms.insurer_id, "synthetic": True}

    @app.post("/v1/members/verify", tags=["members"])
    def verify_member(body: MemberVerificationRequest) -> MemberVerification:
        member = terms.member_for(body.patient_name)
        if member is None:
            return MemberVerification(found=False, insurer_id=terms.insurer_id)
        return MemberVerification(
            found=True,
            insurer_id=terms.insurer_id,
            policy_id=terms.policy_id,
            member_id=member.member_id,
            name=member.name,
            relationship=member.relationship,
            role=member.role,
        )

    @app.get("/v1/policies/{policy_id}", tags=["policies"])
    def get_policy(policy_id: str) -> PolicyTerms:
        return policy_for(policy_id, "GET policy")

    @app.get("/v1/policies/{policy_id}/balances", tags=["policies"])
    def get_balances(policy_id: str) -> BenefitState:
        policy = policy_for(policy_id, "GET balances")
        if injector.take_stale():
            injector.record("stale_balances GET balances -> annual amounts")
            return annual_reset(policy, data.balances.policy_year_start)
        return data.balances

    @app.post("/v1/policies/{policy_id}/coverage", tags=["coverage"])
    def check_coverage(policy_id: str, body: CoverageRequest) -> CoverageResponse:
        policy = policy_for(policy_id, "POST coverage")
        if all(m.member_id != body.member_id for m in policy.members):
            raise HTTPException(status_code=404, detail="member not found on this policy")
        decisions = []
        for item in body.lines:
            line = ClaimLine(
                line_id=item.line_id,
                description="coverage check",
                amount=ZERO,
                code=item.code,
                category=item.category,
            )
            reason = exclusion_reason(policy, line)
            if reason is not None:
                decisions.append(
                    CoverageLineDecision(
                        line_id=item.line_id,
                        code=item.code,
                        covered=False,
                        reason=reason,
                        clause_id=policy.clauses.exclusion,
                    )
                )
                continue
            needs_preauth = (
                body.status is ClaimStatus.PROJECTED
                and item.code is not None
                and item.code in policy.preauth_required_codes
            )
            decisions.append(
                CoverageLineDecision(
                    line_id=item.line_id,
                    code=item.code,
                    covered=True,
                    reason=(
                        "covered subject to pre-authorisation "
                        f"({policy.clauses.preauthorization}); approval is not guaranteed"
                        if needs_preauth
                        else None
                    ),
                    clause_id=(
                        policy.clauses.preauthorization
                        if needs_preauth
                        else _covered_clause(policy, item.category)
                    ),
                )
            )
        return CoverageResponse(
            policy_id=policy.policy_id, member_id=body.member_id, lines=decisions
        )

    @app.post("/v1/policies/{policy_id}/preauthorization", tags=["preauthorization"])
    def preauthorization(policy_id: str, claim: Claim) -> PreauthResponse:
        policy = policy_for(policy_id, "POST preauthorization")
        return PreauthResponse(policy_id=policy.policy_id, rules=authorization_rules(policy, claim))

    @app.post("/v1/policies/{policy_id}/claims/simulate", tags=["claims"])
    def simulate_claim(policy_id: str, body: ClaimSimulationRequest) -> ClaimSimulationResponse:
        """Simulate this payer's share on the current balances; balances are never changed."""
        policy = policy_for(policy_id, "POST claims/simulate")
        claim = body.claim
        residual = body.residual_by_line or {line.line_id: line.amount for line in claim.lines}
        try:
            payer, ledger = adjudicate_payer(
                policy,
                data.balances,
                claim,
                residual,
                body.rank,
                primary_deductible=body.primary_deductible,
            )
        except CoverageError as err:
            raise HTTPException(
                status_code=404, detail="patient is not a member of this policy"
            ) from err
        return ClaimSimulationResponse(policy_id=policy.policy_id, payer=payer, ledger=ledger)

    return app


def _reference_app(insurer_id: str) -> FastAPI:
    data = load_insurer_data(POLICY_DIR / REFERENCE_FIXTURES[insurer_id])
    raw = os.environ.get("DUCO_MOCK_FAULTS", "").strip()
    faults = FaultPlan.model_validate_json(raw) if raw else None
    return create_insurer_app(data, faults)


def insurer1_app() -> FastAPI:
    """uvicorn factory for the Insurer1 reference service."""
    return _reference_app("insurer1")


def insurer2_app() -> FastAPI:
    """uvicorn factory for the Insurer2 reference service."""
    return _reference_app("insurer2")


__all__ = [
    "CORRELATION_HEADER",
    "POLICY_DIR",
    "REFERENCE_FIXTURES",
    "create_insurer_app",
    "insurer1_app",
    "insurer2_app",
    "load_insurer_data",
]
