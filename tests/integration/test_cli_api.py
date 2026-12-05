"""CLI and HTTP API drive the real offline graph (silent speech for speed)."""

from __future__ import annotations

import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from duco_agent.api.app import create_app
from duco_agent.cli import main
from duco_agent.config.settings import Settings
from duco_agent.demo import REFERENCE_INPUTS, SCENARIOS, scenario_runner


class SilentTts:
    name = "silent-test"

    def synthesize(self, text: str, out_path: Path) -> None:
        with wave.open(str(out_path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(8000)
            wav.writeframes(b"\x00\x00" * 8000 * 2)


@pytest.fixture(autouse=True)
def silent_speech(monkeypatch) -> None:
    monkeypatch.setattr(
        "duco_agent.orchestration.runner.default_providers", lambda settings: [SilentTts()]
    )


# --- CLI ---------------------------------------------------------------------------------
def test_cli_standard_demo_reports_golden_figures(tmp_path, capsys) -> None:
    assert main(["--runs-root", str(tmp_path), "demo"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("OFFLINE (simulated models")
    assert "Recommended out-of-pocket:    INR 26,500" in out
    assert "Employee-first out-of-pocket: INR 29,600" in out
    assert "completed_provisional" in out


def test_cli_missing_evidence_pauses_then_resume_rejects(tmp_path, capsys) -> None:
    assert main(["--runs-root", str(tmp_path), "demo", "--scenario", "missing-evidence"]) == 0
    out = capsys.readouterr().out
    assert "PAUSED for review" in out
    run_id = next(
        line.split()[1].rstrip(":") for line in out.splitlines() if line.startswith("Run ")
    )
    code = main(
        ["--runs-root", str(tmp_path), "resume", run_id, "--action", "reject", "--reviewer", "qa"]
    )
    assert code == 1  # rejected runs end as failed
    assert "Rejected by reviewer qa" in capsys.readouterr().out


def test_cli_auto_approve_completes_missing_evidence(tmp_path, capsys) -> None:
    args = ["--runs-root", str(tmp_path), "demo", "--scenario", "missing-evidence"]
    assert main([*args, "--auto-approve", "demo-reviewer"]) == 0
    out = capsys.readouterr().out
    assert "auto-approving as reviewer 'demo-reviewer'" in out
    assert out.rstrip().splitlines()[-1].endswith("metrics.json")


def test_cli_run_on_user_files(tmp_path, capsys) -> None:
    files = [str(p) for p in sorted(REFERENCE_INPUTS.iterdir())]
    assert main(["--runs-root", str(tmp_path), "run", *files, "--employee-first"]) == 0
    out = capsys.readouterr().out
    assert "Selected order (employee_first)" in out


# --- API ---------------------------------------------------------------------------------
@pytest.fixture
def client(tmp_path) -> TestClient:
    settings = Settings()
    runner = scenario_runner(settings, SCENARIOS["standard"], runs_root=tmp_path)
    return TestClient(create_app(runner, settings))


def upload(names: list[Path]) -> list:
    return [("files", (p.name, p.read_bytes())) for p in names]


def test_api_runs_a_case_and_serves_artefacts(client) -> None:
    assert client.get("/health").json() == {"status": "ok", "mode": "offline"}
    res = client.post("/v1/cases", files=upload(sorted(REFERENCE_INPUTS.iterdir())))
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "completed_provisional"
    assert body["figures"]["recommended_out_of_pocket"] == "26500.00"
    assert body["figures"]["employee_first_out_of_pocket"] == "29600.00"
    run_id = body["run_id"]
    assert client.get(f"/v1/cases/{run_id}").json()["artifacts"] == body["artifacts"]
    case = client.get(f"/v1/cases/{run_id}/case").json()
    assert case["optimization"]["savings"] == "3100.00"
    pdf = next(n for n in body["artifacts"] if n.endswith(".pdf"))
    got = client.get(f"/v1/cases/{run_id}/artifacts/{pdf}")
    assert got.status_code == 200 and got.content.startswith(b"%PDF")
    assert client.get(f"/v1/cases/{run_id}/artifacts/..%2F..%2Fpyproject.toml").status_code == 404
    assert client.get("/v1/cases/nope").status_code == 404


def test_api_review_flow(client) -> None:
    files = [p for p in sorted(REFERENCE_INPUTS.iterdir()) if p.suffix != ".pdf"]
    body = client.post("/v1/cases", files=upload(files)).json()
    assert body["paused"] and body["status"] == "needs_review"
    run_id = body["run_id"]
    res = client.post(f"/v1/cases/{run_id}/review", json={"action": "reject", "reviewer": "qa"})
    assert res.json()["status"] == "failed"
    again = client.post(f"/v1/cases/{run_id}/review", json={"action": "approve", "reviewer": "x"})
    assert again.status_code == 409


def test_api_rejects_oversized_upload(tmp_path) -> None:
    settings = Settings(max_upload_bytes=10)
    runner = scenario_runner(settings, SCENARIOS["standard"], runs_root=tmp_path)
    client = TestClient(create_app(runner, settings))
    res = client.post("/v1/cases", files=[("files", ("q.txt", b"x" * 100))])
    assert res.status_code == 413
