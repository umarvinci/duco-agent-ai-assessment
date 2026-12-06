"""Mock insurer services through the typed client, in-process (offline, simulated).

Expected money values are derived by hand from the synthetic fixtures, not by running
the engine:

Priya PT on Plan A as primary (deductible left 5000.00, OPD left 20000.00, share 0.90):
  line 1: 3000 fully to deductible (2000 left) -> 0.00
  line 2: 15000 - 2000 = 13000 x 0.90 = 11700.00 (OPD left 8300.00)
  line 3: 12000 x 0.90 = 10800.00, capped at OPD 8300.00
  total 20000.00; residual 3000 / 3300 / 3700.
Same claim on Plan B as rank 2 on that residual (Priya's deductible left 10000.00):
  3000 + 3300 + 3700 = 10000 all absorbed by the deductible -> 0.00.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

import pytest
from cob_helpers import ROOT, A, B, aarav_surgery, priya_pt
from fastapi import FastAPI
from starlette.testclient import TestClient

from duco_agent.domain.claims import ClaimStatus
from duco_agent.domain.policy import BenefitCategory, MemberRole
from duco_agent.insurance.api import (
    REFERENCE_FIXTURES,
    create_insurer_app,
    load_insurer_data,
)
from duco_agent.insurance.client import (
    HttpInsurerClient,
    InsurerUnavailableError,
    PolicyNotFoundError,
    in_process_client,
)
from duco_agent.insurance.directory import reference_directory
from duco_agent.insurance.models import (
    ClaimSimulationRequest,
    CoverageLine,
    CoverageRequest,
    FaultPlan,
    InsurerData,
)

D = Decimal
POLICIES = {"insurer1": A, "insurer2": B}


def _data(insurer_id: str) -> InsurerData:
    return load_insurer_data(ROOT / "fixtures" / "policies" / REFERENCE_FIXTURES[insurer_id])


class RecordingSleep:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def _client(
    insurer_id: str,
    faults: FaultPlan | None = None,
    data: InsurerData | None = None,
    sleep: Callable[[float], None] | None = None,
    **kwargs: object,
) -> tuple[HttpInsurerClient, FastAPI]:
    app = create_insurer_app(data or _data(insurer_id), faults)
    client = in_process_client(insurer_id, app, sleep=sleep or RecordingSleep(), **kwargs)
    return client, app


# --- member verification, policy and balances ---------------------------------------


@pytest.mark.parametrize(
    ("insurer_id", "name", "relationship", "role", "member_id"),
    [
        ("insurer1", "Priya Sen", "self", MemberRole.EMPLOYEE, "SYN-A-M01"),
        ("insurer1", "Aarav Sen", "spouse", MemberRole.DEPENDENT, "SYN-A-M02"),
        ("insurer2", "Aarav Sen", "self", MemberRole.EMPLOYEE, "SYN-B-M01"),
        ("insurer2", "Priya Sen", "spouse", MemberRole.DEPENDENT, "SYN-B-M02"),
    ],
)
def test_verify_reference_members(
    insurer_id: str, name: str, relationship: str, role: MemberRole, member_id: str
) -> None:
    client, _ = _client(insurer_id)
    result = client.verify_member(f"  {name.upper()} ")
    assert result.found is True
    assert result.insurer_id == insurer_id
    assert result.policy_id == POLICIES[insurer_id]
    assert result.member_id == member_id
    assert result.name == name
    assert result.relationship == relationship
    assert result.role is role


@pytest.mark.parametrize("insurer_id", ["insurer1", "insurer2"])
def test_unknown_person_is_not_found(insurer_id: str) -> None:
    client, _ = _client(insurer_id)
    result = client.verify_member("Unknown Person")
    assert result.found is False
    assert result.insurer_id == insurer_id
    assert (result.policy_id, result.member_id, result.role) == (None, None, None)


@pytest.mark.parametrize("insurer_id", ["insurer1", "insurer2"])
def test_policy_and_balances_match_fixture(insurer_id: str) -> None:
    data = _data(insurer_id)
    client, _ = _client(insurer_id)
    assert client.get_policy(POLICIES[insurer_id]) == data.terms
    assert client.get_balances(POLICIES[insurer_id]) == data.balances


def test_plan_a_balances_exact_values() -> None:
    client, _ = _client("insurer1")
    balances = client.get_balances(A)
    assert balances.family_sum_insured_remaining == D("300000.00")
    assert balances.opd_sublimit_remaining == D("20000.00")
    assert balances.deductible_remaining == {"SYN-A-M01": D("5000.00"), "SYN-A-M02": D("10000.00")}


def test_unknown_policy_is_404_without_retry() -> None:
    client, _ = _client("insurer1")
    with pytest.raises(PolicyNotFoundError, match="unknown policy"):
        client.get_policy(B)
    assert [c.outcome for c in client.calls] == ["error"]


@pytest.mark.parametrize("insurer_id", ["insurer1", "insurer2"])
def test_openapi_and_health(insurer_id: str) -> None:
    app = create_insurer_app(_data(insurer_id))
    http = TestClient(app)
    spec = http.get("/openapi.json").json()
    assert "synthetic" in spec["info"]["title"].lower()
    assert "non-binding" in spec["info"]["description"].lower()
    assert set(spec["paths"]) == {
        "/health",
        "/v1/members/verify",
        "/v1/policies/{policy_id}",
        "/v1/policies/{policy_id}/balances",
        "/v1/policies/{policy_id}/coverage",
        "/v1/policies/{policy_id}/preauthorization",
        "/v1/policies/{policy_id}/claims/simulate",
    }
    assert http.get("/health").json() == {
        "status": "ok",
        "insurer_id": insurer_id,
        "synthetic": True,
    }


# --- coverage and pre-authorisation --------------------------------------------------


def _coverage_request(member_id: str, status: ClaimStatus = ClaimStatus.ACTUAL) -> CoverageRequest:
    return CoverageRequest(
        member_id=member_id,
        status=status,
        lines=[
            CoverageLine(line_id="1", code="97110", category=BenefitCategory.OPD),
            CoverageLine(line_id="2", code="29888", category=BenefitCategory.IPD),
        ],
    )


def test_coverage_default_covered() -> None:
    client, _ = _client("insurer1")
    response = client.check_coverage(A, _coverage_request("SYN-A-M01"))
    assert response.policy_id == A
    assert response.member_id == "SYN-A-M01"
    assert [(d.line_id, d.covered, d.reason, d.clause_id) for d in response.lines] == [
        ("1", True, None, "A-OPD-1"),
        ("2", True, None, "A-SI-1"),
    ]


def test_coverage_projected_preauth_code_is_flagged() -> None:
    client, _ = _client("insurer2")
    response = client.check_coverage(B, _coverage_request("SYN-B-M01", ClaimStatus.PROJECTED))
    surgery = response.lines[1]
    assert surgery.covered is True
    assert surgery.clause_id == "B-PA-1"
    assert surgery.reason is not None and "pre-authorisation" in surgery.reason


def test_coverage_excluded_code_and_opd_not_covered() -> None:
    base = _data("insurer1")
    terms = base.terms.model_copy(update={"excluded_codes": ("29888",), "opd_covered": False})
    client, _ = _client("insurer1", data=InsurerData(terms=terms, balances=base.balances))
    opd, surgery = client.check_coverage(A, _coverage_request("SYN-A-M02")).lines
    assert (opd.covered, opd.clause_id) == (False, "A-EXC-1")
    assert opd.reason is not None and "outpatient services not covered" in opd.reason
    assert (surgery.covered, surgery.clause_id) == (False, "A-EXC-1")
    assert surgery.reason is not None and "29888" in surgery.reason


def test_coverage_unknown_member_is_404() -> None:
    client, _ = _client("insurer1")
    with pytest.raises(PolicyNotFoundError, match="member not found"):
        client.check_coverage(A, _coverage_request("SYN-B-M01"))


def test_preauthorization_projected_surgery_requires_documents() -> None:
    client, _ = _client("insurer2")
    response = client.preauthorization(B, aarav_surgery())
    assert response.policy_id == B
    assert [(r.code, r.required, r.retrospective) for r in response.rules] == [
        ("29888", True, False),
        ("29881", True, False),
    ]
    assert all(r.clause_id == "B-PA-1" and len(r.documents) == 5 for r in response.rules)
    assert all("not guaranteed" in r.note for r in response.rules)


def test_preauthorization_completed_pt_is_retrospective() -> None:
    client, _ = _client("insurer1")
    response = client.preauthorization(A, priya_pt())
    assert [(r.code, r.required, r.retrospective) for r in response.rules] == [
        ("97161", False, True),
        ("97110", False, True),
    ]
    assert all(len(r.documents) == 6 for r in response.rules)


# --- claim simulation ---------------------------------------------------------------


def test_simulate_primary_plan_a_and_balances_unchanged() -> None:
    client, _ = _client("insurer1")
    before = client.get_balances(A)
    response = client.simulate_claim(A, ClaimSimulationRequest(claim=priya_pt()))
    assert response.non_binding is True
    assert response.policy_id == A
    assert response.payer.rank == 1
    assert [ln.paid for ln in response.payer.lines] == [D("0.00"), D("11700.00"), D("8300.00")]
    assert response.payer.paid == D("20000.00")
    assert response.payer.state_after.opd_sublimit_remaining == D("0.00")
    assert response.payer.state_after.deductible_remaining["SYN-A-M01"] == D("0.00")
    assert {e.clause_id for e in response.ledger} >= {"A-DED-1", "A-COI-1", "A-OPD-1"}
    assert client.get_balances(A) == before


def test_simulate_secondary_plan_b_on_residual() -> None:
    client, _ = _client("insurer2")
    before = client.get_balances(B)
    request = ClaimSimulationRequest(
        claim=priya_pt(),
        rank=2,
        residual_by_line={"1": D("3000"), "2": D("3300"), "3": D("3700")},
    )
    response = client.simulate_claim(B, request)
    assert response.payer.rank == 2
    assert [ln.base for ln in response.payer.lines] == [D("3000"), D("3300"), D("3700")]
    assert [ln.deductible for ln in response.payer.lines] == [D("3000"), D("3300"), D("3700")]
    assert response.payer.paid == D("0.00")
    assert response.payer.state_after.deductible_remaining["SYN-B-M02"] == D("0")
    assert client.get_balances(B) == before


def test_simulate_non_member_is_404() -> None:
    client, _ = _client("insurer1")
    claim = priya_pt().model_copy(update={"patient_name": "Unknown Person"})
    with pytest.raises(PolicyNotFoundError, match="not a member"):
        client.simulate_claim(A, ClaimSimulationRequest(claim=claim))


# --- fault injection and recovery ---------------------------------------------------


def test_transient_failures_recovered_with_backoff() -> None:
    sleep = RecordingSleep()
    client, app = _client("insurer1", FaultPlan(transient_failures=2), sleep=sleep)
    assert client.get_policy(A).policy_id == A
    assert [(c.attempt, c.outcome, c.status_code) for c in client.calls] == [
        (1, "retry", 503),
        (2, "retry", 503),
        (3, "ok", 200),
    ]
    assert sleep.calls == [0.05, 0.1]
    assert len(app.state.fault_log) == 2
    assert all(entry.startswith("transient_failure") for entry in app.state.fault_log)


def test_persistent_failure_raises_unavailable_after_bounded_attempts() -> None:
    sleep = RecordingSleep()
    client, _ = _client("insurer1", FaultPlan(transient_failures=5), sleep=sleep, max_attempts=3)
    with pytest.raises(InsurerUnavailableError) as info:
        client.get_balances(A)
    assert info.value.attempts == 3
    assert "503" in info.value.last_error
    assert [c.outcome for c in client.calls] == ["retry", "retry", "error"]
    assert sleep.calls == [0.05, 0.1]


def test_simulated_gateway_timeout_is_retried() -> None:
    client, app = _client("insurer2", FaultPlan(timeouts=1))
    assert client.verify_member("Aarav Sen").found is True
    assert [(c.outcome, c.status_code) for c in client.calls] == [("retry", 504), ("ok", 200)]
    assert app.state.fault_log[0].startswith("timeout")


def test_malformed_response_is_retried_then_ok() -> None:
    client, app = _client("insurer1", FaultPlan(malformed=1))
    assert client.get_balances(A).policy_id == A
    first, second = client.calls
    assert (first.outcome, first.status_code) == ("retry", 200)
    assert first.error is not None and "malformed" in first.error
    assert second.outcome == "ok"
    assert app.state.fault_log[0].startswith("malformed")


def test_unavailable_policy_is_not_retried() -> None:
    client, app = _client("insurer1", FaultPlan(unavailable_policies=(A,)))
    with pytest.raises(PolicyNotFoundError, match="policy unavailable"):
        client.get_policy(A)
    assert [(c.outcome, c.status_code) for c in client.calls] == [("error", 404)]
    assert app.state.fault_log == ["unavailable_policy GET policy -> 404"]


def test_stale_balances_once_then_real() -> None:
    client, app = _client("insurer1", FaultPlan(stale_balances_once=True))
    stale = client.get_balances(A)
    assert stale.family_sum_insured_remaining == D("500000.00")
    assert stale.opd_sublimit_remaining == D("25000.00")
    assert stale.deductible_remaining == {"SYN-A-M01": D("10000.00"), "SYN-A-M02": D("10000.00")}
    assert client.get_balances(A) == _data("insurer1").balances
    assert len(app.state.fault_log) == 1


def test_correlation_id_echoed_and_recorded() -> None:
    client, app = _client("insurer1", FaultPlan(transient_failures=1), correlation_id="case-123")
    client.get_policy(A)
    assert [c.correlation_id for c in client.calls] == ["case-123", "case-123"]
    raw = TestClient(app).get("/health", headers={"X-Correlation-ID": "abc"})
    assert raw.headers["X-Correlation-ID"] == "abc"


def test_faults_do_not_apply_to_health() -> None:
    app = create_insurer_app(_data("insurer1"), FaultPlan(transient_failures=3))
    assert TestClient(app).get("/health").status_code == 200
    assert app.state.fault_log == []


# --- directory ----------------------------------------------------------------------


def test_reference_directory_merges_calls() -> None:
    directory = reference_directory(sleep=RecordingSleep(), correlation_id="case-9")
    assert directory.ids() == ["insurer1", "insurer2"]
    assert directory["insurer1"].verify_member("Priya Sen").role is MemberRole.EMPLOYEE
    assert directory["insurer2"].verify_member("Priya Sen").role is MemberRole.DEPENDENT
    calls = directory.all_calls()
    assert [c.insurer_id for c in calls] == ["insurer1", "insurer2"]
    assert all(c.correlation_id == "case-9" and c.outcome == "ok" for c in calls)


def test_reference_directory_applies_faults_per_insurer() -> None:
    sleep = RecordingSleep()
    directory = reference_directory({"insurer2": FaultPlan(transient_failures=1)}, sleep=sleep)
    directory["insurer1"].get_policy(A)
    directory["insurer2"].get_policy(B)
    assert [(c.insurer_id, c.outcome) for c in directory.all_calls()] == [
        ("insurer1", "ok"),
        ("insurer2", "retry"),
        ("insurer2", "ok"),
    ]
    assert sleep.calls == [0.05]
