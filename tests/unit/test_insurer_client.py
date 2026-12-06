"""HttpInsurerClient retry/error policy against scripted transports (no network, no app)."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

import httpx
import pytest
from cob_helpers import A, load_reference, priya_pt

from duco_agent.config.settings import Settings
from duco_agent.insurance.client import (
    HttpInsurerClient,
    InsurerResponseError,
    InsurerUnavailableError,
    PolicyNotFoundError,
)
from duco_agent.insurance.directory import InsurerDirectory, directory_from_settings
from duco_agent.insurance.models import ClaimSimulationRequest, FaultPlan

Step = Callable[[httpx.Request], httpx.Response]
BALANCES = load_reference()[1][A]


def _ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=BALANCES.model_dump_json().encode())


def _status(code: int) -> Step:
    return lambda request: httpx.Response(code, json={"detail": f"scripted {code}"})


def _raise(exc: Exception) -> Step:
    def step(request: httpx.Request) -> httpx.Response:
        raise exc

    return step


def _client(steps: list[Step], max_attempts: int = 3) -> tuple[HttpInsurerClient, list[float]]:
    sleeps: list[float] = []
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return steps[len(seen) - 1](request)

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://mock")
    client = HttpInsurerClient(
        "insurer1", http, max_attempts=max_attempts, sleep=sleeps.append, correlation_id="c-1"
    )
    return client, sleeps


def test_success_first_attempt_records_ok() -> None:
    client, sleeps = _client([_ok])
    assert client.get_balances(A) == BALANCES
    (record,) = client.calls
    assert (record.attempt, record.outcome, record.status_code) == (1, "ok", 200)
    assert record.endpoint == f"GET /v1/policies/{A}/balances"
    assert record.correlation_id == "c-1"
    assert sleeps == []


def test_transport_timeout_then_success() -> None:
    client, sleeps = _client([_raise(httpx.ReadTimeout("slow")), _ok])
    assert client.get_balances(A) == BALANCES
    first = client.calls[0]
    assert (first.outcome, first.status_code) == ("retry", None)
    assert first.error is not None and "ReadTimeout" in first.error
    assert sleeps == [0.05]


def test_connect_error_exhausts_attempts() -> None:
    client, sleeps = _client([_raise(httpx.ConnectError("refused"))] * 4, max_attempts=4)
    with pytest.raises(InsurerUnavailableError) as info:
        client.get_policy(A)
    assert info.value.attempts == 4
    assert "ConnectError" in info.value.last_error
    assert sleeps == [0.05, 0.1, 0.2]
    assert [c.outcome for c in client.calls] == ["retry", "retry", "retry", "error"]


@pytest.mark.parametrize("code", [502, 503, 504])
def test_retryable_status_codes(code: int) -> None:
    client, _ = _client([_status(code), _ok])
    assert client.get_balances(A) == BALANCES
    assert [c.status_code for c in client.calls] == [code, 200]


def test_schema_invalid_body_is_retried_then_unavailable() -> None:
    def wrong(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"policy_id": A})

    client, _ = _client([wrong] * 3)
    with pytest.raises(InsurerUnavailableError) as info:
        client.get_balances(A)
    assert info.value.attempts == 3
    assert "malformed response" in info.value.last_error
    assert [c.outcome for c in client.calls] == ["retry", "retry", "error"]


def test_not_found_and_client_errors_are_not_retried() -> None:
    client, sleeps = _client([_status(404)])
    with pytest.raises(PolicyNotFoundError, match="scripted 404"):
        client.get_policy("missing")
    client2, _ = _client([_status(422)])
    with pytest.raises(InsurerResponseError, match="422"):
        client2.get_policy(A)
    client3, _ = _client([_status(500)])
    with pytest.raises(InsurerResponseError, match="500"):
        client3.get_policy(A)
    assert sleeps == []
    assert [len(c.calls) for c in (client, client2, client3)] == [1, 1, 1]


def test_request_body_is_json_with_decimal_strings_and_correlation_header() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(503)

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://mock")
    client = HttpInsurerClient("insurer1", http, max_attempts=1, correlation_id="c-2")
    request = ClaimSimulationRequest(claim=priya_pt(), rank=2, residual_by_line=None)
    with pytest.raises(InsurerUnavailableError):
        client.simulate_claim(A, request)
    sent = captured[0]
    assert sent.headers["X-Correlation-ID"] == "c-2"
    assert b'"amount":"3000.00"' in sent.content


def test_simulation_request_rejects_residual_above_line_amount() -> None:
    with pytest.raises(ValueError, match="between 0 and its amount"):
        ClaimSimulationRequest(
            claim=priya_pt(),
            rank=2,
            residual_by_line={"1": Decimal("3000.01"), "2": Decimal("0"), "3": Decimal("0")},
        )
    with pytest.raises(ValueError, match="exactly the claim's line ids"):
        ClaimSimulationRequest(claim=priya_pt(), rank=2, residual_by_line={"1": Decimal("1")})


def test_directory_from_settings_uses_urls_or_in_process() -> None:
    remote = directory_from_settings(
        Settings(insurer1_url="http://insurer1:8001", insurer_max_attempts=2),
        faults={"insurer2": FaultPlan(transient_failures=1)},
        sleep=lambda s: None,
    )
    insurer1 = remote["insurer1"]
    assert isinstance(insurer1, HttpInsurerClient)
    assert str(insurer1.http.base_url) == "http://insurer1:8001"
    assert insurer1.max_attempts == 2
    assert remote["insurer2"].get_policy("SYN-INS2-PLAN-B-0001").insurer_id == "insurer2"
    assert [c.outcome for c in remote.all_calls()] == ["retry", "ok"]


def test_directory_tolerates_clients_without_call_records() -> None:
    class Fake:
        insurer_id = "fake"

    directory = InsurerDirectory({"fake": Fake()})  # type: ignore[dict-item]
    assert directory.ids() == ["fake"]
    assert "fake" in directory
    assert directory.all_calls() == []
