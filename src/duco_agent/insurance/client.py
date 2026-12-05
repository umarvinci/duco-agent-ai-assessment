"""Typed, retrying clients for the insurer APIs (mock today, real adapters later).

Orchestration depends only on the ``InsurerClient`` Protocol, so the same workflow runs
against in-process mock apps, the docker-compose mock services or a future adapter.

Retry policy (bounded, visible in ``calls``): transport errors and timeouts, HTTP
502/503/504 and malformed responses (invalid JSON or a body that fails schema
validation) are retried up to ``max_attempts`` with exponential backoff
``backoff_seconds * 2 ** (attempt - 1)``. Exhausting the attempts raises
``InsurerUnavailableError`` whatever the last failure was (malformed bodies included),
because in every case the service could not provide a usable answer. A 404 raises
``PolicyNotFoundError`` and any other 4xx/5xx raises ``InsurerResponseError`` at once:
deterministic rejections are never retried.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any, Literal, Protocol, TypeVar

import httpx
from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.testclient import TestClient

from duco_agent.domain.claims import Claim
from duco_agent.domain.policy import BenefitState, PolicyTerms
from duco_agent.insurance.api import CORRELATION_HEADER
from duco_agent.insurance.models import (
    ClaimSimulationRequest,
    ClaimSimulationResponse,
    CoverageRequest,
    CoverageResponse,
    MemberVerification,
    MemberVerificationRequest,
    PreauthResponse,
)

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({502, 503, 504})
_ModelT = TypeVar("_ModelT", bound=BaseModel)


class InsurerError(Exception):
    """Base error for insurer API calls."""


class InsurerUnavailableError(InsurerError):
    """The insurer gave no usable answer within the bounded retry budget."""

    def __init__(self, message: str, *, attempts: int, last_error: str) -> None:
        super().__init__(message)
        self.attempts = attempts
        self.last_error = last_error


class InsurerResponseError(InsurerError):
    """The insurer rejected the request (non-retryable 4xx/5xx other than 404)."""


class PolicyNotFoundError(InsurerError):
    """Unknown or unavailable policy, or a member not found on the policy (HTTP 404)."""


class CallRecord(BaseModel):
    """One HTTP attempt, kept for the execution trace (no request or response content)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    insurer_id: str
    endpoint: str
    attempt: int
    status_code: int | None
    outcome: Literal["ok", "retry", "error"]
    latency_ms: int
    correlation_id: str | None
    error: str | None


class InsurerClient(Protocol):
    insurer_id: str

    def verify_member(self, patient_name: str) -> MemberVerification: ...

    def get_policy(self, policy_id: str) -> PolicyTerms: ...

    def get_balances(self, policy_id: str) -> BenefitState: ...

    def check_coverage(self, policy_id: str, request: CoverageRequest) -> CoverageResponse: ...

    def preauthorization(self, policy_id: str, claim: Claim) -> PreauthResponse: ...

    def simulate_claim(
        self, policy_id: str, request: ClaimSimulationRequest
    ) -> ClaimSimulationResponse: ...


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200]
    if isinstance(body, dict) and "detail" in body:
        return str(body["detail"])[:200]
    return str(body)[:200]


class HttpInsurerClient:
    """``InsurerClient`` over any ``httpx.Client`` (real HTTP or an in-process TestClient)."""

    def __init__(
        self,
        insurer_id: str,
        http: httpx.Client,
        *,
        max_attempts: int = 3,
        backoff_seconds: float = 0.05,
        sleep: Callable[[float], None] = time.sleep,
        correlation_id: str | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self.insurer_id = insurer_id
        self.http = http
        self.max_attempts = max_attempts
        self.backoff_seconds = backoff_seconds
        self.sleep = sleep
        self.correlation_id = correlation_id
        self.calls: list[CallRecord] = []

    def verify_member(self, patient_name: str) -> MemberVerification:
        body = MemberVerificationRequest(patient_name=patient_name)
        return self._call("POST", "/v1/members/verify", MemberVerification, body)

    def get_policy(self, policy_id: str) -> PolicyTerms:
        return self._call("GET", f"/v1/policies/{policy_id}", PolicyTerms)

    def get_balances(self, policy_id: str) -> BenefitState:
        return self._call("GET", f"/v1/policies/{policy_id}/balances", BenefitState)

    def check_coverage(self, policy_id: str, request: CoverageRequest) -> CoverageResponse:
        path = f"/v1/policies/{policy_id}/coverage"
        return self._call("POST", path, CoverageResponse, request)

    def preauthorization(self, policy_id: str, claim: Claim) -> PreauthResponse:
        path = f"/v1/policies/{policy_id}/preauthorization"
        return self._call("POST", path, PreauthResponse, claim)

    def simulate_claim(
        self, policy_id: str, request: ClaimSimulationRequest
    ) -> ClaimSimulationResponse:
        path = f"/v1/policies/{policy_id}/claims/simulate"
        return self._call("POST", path, ClaimSimulationResponse, request)

    def _record(
        self,
        endpoint: str,
        attempt: int,
        started: float,
        outcome: Literal["ok", "retry", "error"],
        *,
        response: httpx.Response | None = None,
        error: str | None = None,
    ) -> None:
        echoed = response.headers.get(CORRELATION_HEADER) if response is not None else None
        record = CallRecord(
            insurer_id=self.insurer_id,
            endpoint=endpoint,
            attempt=attempt,
            status_code=response.status_code if response is not None else None,
            outcome=outcome,
            latency_ms=round((time.perf_counter() - started) * 1000),
            correlation_id=echoed or self.correlation_id,
            error=error,
        )
        self.calls.append(record)
        logger.info("insurer call", extra={"insurer_call": record.model_dump()})

    def _call(
        self,
        method: str,
        path: str,
        model: type[_ModelT],
        body: BaseModel | None = None,
    ) -> _ModelT:
        endpoint = f"{method} {path}"
        headers = {CORRELATION_HEADER: self.correlation_id} if self.correlation_id else {}
        payload: Any = body.model_dump(mode="json") if body is not None else None
        last_error = ""
        for attempt in range(1, self.max_attempts + 1):
            if attempt > 1:
                self.sleep(self.backoff_seconds * 2 ** (attempt - 2))
            retry_outcome: Literal["retry", "error"] = (
                "retry" if attempt < self.max_attempts else "error"
            )
            started = time.perf_counter()
            try:
                response = self.http.request(method, path, json=payload, headers=headers)
            except httpx.TransportError as err:  # includes httpx.TimeoutException
                last_error = f"{type(err).__name__}: {err}"[:200]
                self._record(endpoint, attempt, started, retry_outcome, error=last_error)
                continue
            status = response.status_code
            if status in RETRYABLE_STATUS:
                last_error = f"HTTP {status}: {_detail(response)}"
                self._record(
                    endpoint, attempt, started, retry_outcome, response=response, error=last_error
                )
                continue
            if status == 404:
                error = f"HTTP 404: {_detail(response)}"
                self._record(endpoint, attempt, started, "error", response=response, error=error)
                raise PolicyNotFoundError(f"{self.insurer_id} {endpoint}: {error}")
            if status >= 400:
                error = f"HTTP {status}: {_detail(response)}"
                self._record(endpoint, attempt, started, "error", response=response, error=error)
                raise InsurerResponseError(f"{self.insurer_id} {endpoint}: {error}")
            try:
                result = model.model_validate_json(response.content)
            except ValidationError as err:
                last_error = f"malformed response: {err.error_count()} validation error(s)"
                self._record(
                    endpoint, attempt, started, retry_outcome, response=response, error=last_error
                )
                continue
            self._record(endpoint, attempt, started, "ok", response=response)
            return result
        raise InsurerUnavailableError(
            f"{self.insurer_id} {endpoint} failed after {self.max_attempts} attempts: {last_error}",
            attempts=self.max_attempts,
            last_error=last_error,
        )


def in_process_client(insurer_id: str, app: FastAPI, **kwargs: Any) -> HttpInsurerClient:
    """Client bound to an in-process app (offline: no sockets, no network)."""
    return HttpInsurerClient(insurer_id, TestClient(app, raise_server_exceptions=False), **kwargs)


__all__ = [
    "CallRecord",
    "HttpInsurerClient",
    "InsurerClient",
    "InsurerError",
    "InsurerResponseError",
    "InsurerUnavailableError",
    "PolicyNotFoundError",
    "in_process_client",
]
