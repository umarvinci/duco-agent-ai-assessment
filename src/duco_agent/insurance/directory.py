"""Registry of insurer clients injected into orchestration (A-001: synthetic insurers only)."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping

import httpx

from duco_agent.config.settings import Settings
from duco_agent.insurance.api import (
    POLICY_DIR,
    REFERENCE_FIXTURES,
    create_insurer_app,
    load_insurer_data,
)
from duco_agent.insurance.client import (
    CallRecord,
    HttpInsurerClient,
    InsurerClient,
    in_process_client,
)
from duco_agent.insurance.models import FaultPlan


class InsurerDirectory:
    """Insurer id -> client. Orchestration looks insurers up here, never constructs them."""

    def __init__(self, clients: Mapping[str, InsurerClient]) -> None:
        self.clients: dict[str, InsurerClient] = dict(clients)

    def __getitem__(self, insurer_id: str) -> InsurerClient:
        return self.clients[insurer_id]

    def __contains__(self, insurer_id: object) -> bool:
        return insurer_id in self.clients

    def ids(self) -> list[str]:
        return list(self.clients)

    def all_calls(self) -> list[CallRecord]:
        """Call records of every client that keeps them, in directory order."""
        calls: list[CallRecord] = []
        for client in self.clients.values():
            calls.extend(getattr(client, "calls", ()))
        return calls


def _reference_client(
    insurer_id: str,
    faults: Mapping[str, FaultPlan] | None,
    *,
    correlation_id: str | None,
    sleep: Callable[[float], None],
    max_attempts: int,
) -> HttpInsurerClient:
    data = load_insurer_data(POLICY_DIR / REFERENCE_FIXTURES[insurer_id])
    app = create_insurer_app(data, (faults or {}).get(insurer_id))
    return in_process_client(
        insurer_id, app, max_attempts=max_attempts, sleep=sleep, correlation_id=correlation_id
    )


def reference_directory(
    faults: Mapping[str, FaultPlan] | None = None,
    *,
    correlation_id: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
    max_attempts: int = 3,
) -> InsurerDirectory:
    """Both reference insurers as in-process mock apps (offline, no network)."""
    return InsurerDirectory(
        {
            insurer_id: _reference_client(
                insurer_id,
                faults,
                correlation_id=correlation_id,
                sleep=sleep,
                max_attempts=max_attempts,
            )
            for insurer_id in REFERENCE_FIXTURES
        }
    )


def directory_from_settings(
    settings: Settings,
    *,
    faults: Mapping[str, FaultPlan] | None = None,
    correlation_id: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> InsurerDirectory:
    """Use the configured mock service URLs (docker compose) when set, else in-process apps.

    ``faults`` only applies to in-process insurers; remote services read their own plan.
    """
    urls = {"insurer1": settings.insurer1_url, "insurer2": settings.insurer2_url}
    clients: dict[str, InsurerClient] = {}
    for insurer_id in REFERENCE_FIXTURES:
        url = urls.get(insurer_id)
        if url:
            clients[insurer_id] = HttpInsurerClient(
                insurer_id,
                httpx.Client(base_url=url, timeout=settings.insurer_timeout_seconds),
                max_attempts=settings.insurer_max_attempts,
                sleep=sleep,
                correlation_id=correlation_id,
            )
        else:
            clients[insurer_id] = _reference_client(
                insurer_id,
                faults,
                correlation_id=correlation_id,
                sleep=sleep,
                max_attempts=settings.insurer_max_attempts,
            )
    return InsurerDirectory(clients)


__all__ = ["InsurerDirectory", "directory_from_settings", "reference_directory"]
