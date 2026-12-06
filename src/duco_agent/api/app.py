"""FastAPI backend: start a case from uploads, inspect it, review it, download artefacts.

    uv run uvicorn duco_agent.api.app:create_app --factory --port 8000

Amounts are returned as strings (Decimal), never floats. Artefacts are served only by the
names recorded for the run, so request paths cannot reach other files.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response

from duco_agent.config.dotenv import load_settings
from duco_agent.config.settings import Settings
from duco_agent.demo import SCENARIOS, scenario_config, scenario_runner
from duco_agent.orchestration.runner import DEFAULT_RUNS_ROOT, CaseRunner, RunOutcome
from duco_agent.orchestration.state import ReviewDecision, ReviewPolicy

MEDIA = {
    "pdf": "application/pdf",
    "html": "text/html",
    "md": "text/markdown",
    "json": "application/json",
    "txt": "text/plain",
    "wav": "audio/wav",
}


def summary(outcome: RunOutcome) -> dict:
    case = outcome.case
    figures = None
    if case is not None:
        selected = case.selected
        figures = {
            "total_expenses": str(selected.billed),
            "employee_first_out_of_pocket": str(case.optimization.baseline.patient_total),
            "recommended_out_of_pocket": str(case.optimization.best.patient_total),
            "savings": str(case.optimization.savings),
            "selected_mode": selected.mode.value,
            "paid_by_policy": {pid: str(selected.paid_by(pid)) for pid in sorted(case.policies)},
            "provisional": case.provisional,
        }
    return {
        "run_id": outcome.run_id,
        "status": outcome.status.value,
        "status_reason": outcome.values.get("status_reason"),
        "paused": outcome.paused,
        "review_request": outcome.review_request,
        "figures": figures,
        "open_issues": [
            {"issue_id": i.issue_id, "message": i.message, "blocking": i.blocking}
            for i in outcome.values.get("issues", {}).values()
            if not i.resolved
        ],
        "artifacts": [a.name for a in outcome.artifacts],
    }


def create_app(runner: CaseRunner | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    runner = runner or scenario_runner(settings, SCENARIOS["standard"], runs_root=DEFAULT_RUNS_ROOT)
    app = FastAPI(title="DuCO-Agent API", version="0.1.0")

    def known(run_id: str) -> RunOutcome:
        outcome = runner.outcome(run_id)
        if not outcome.values:
            raise HTTPException(status_code=404, detail="unknown run")
        return outcome

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "mode": settings.mode.value}

    @app.post("/v1/cases")
    async def start_case(
        files: Annotated[list[UploadFile], File(description="Documents and question")],
        review_policy: Annotated[Literal["provisional", "interrupt"], Form()] = "provisional",
        priority_preference: Annotated[
            Literal["recommended", "employee_first"], Form()
        ] = "recommended",
    ) -> dict:
        payload = []
        for upload in files:
            data = await upload.read(settings.max_upload_bytes + 1)
            if len(data) > settings.max_upload_bytes:
                raise HTTPException(status_code=413, detail=f"{upload.filename} is too large")
            payload.append((Path(upload.filename or "upload").name, data))
        config = scenario_config(
            SCENARIOS["standard"],
            review_policy=ReviewPolicy(review_policy),
            priority_preference=priority_preference,
            scenario_label="api",
        )
        return summary(runner.start(payload, config))

    @app.get("/v1/cases/{run_id}")
    def get_case(run_id: str) -> dict:
        return summary(known(run_id))

    @app.get("/v1/cases/{run_id}/case")
    def case_json(run_id: str) -> Response:
        outcome = known(run_id)
        if outcome.case is None:
            raise HTTPException(status_code=409, detail="no validated case yet")
        return Response(outcome.case.model_dump_json(), media_type="application/json")

    @app.get("/v1/cases/{run_id}/artifacts/{name}")
    def artifact(run_id: str, name: str) -> FileResponse:
        art = next((a for a in known(run_id).artifacts if a.name == name), None)
        if art is None or not art.path.is_file():
            raise HTTPException(status_code=404, detail="unknown artefact")
        return FileResponse(art.path, media_type=MEDIA.get(art.kind), filename=art.name)

    @app.post("/v1/cases/{run_id}/review")
    def review(run_id: str, decision: ReviewDecision) -> dict:
        if not known(run_id).paused:
            raise HTTPException(status_code=409, detail="run is not waiting for review")
        return summary(runner.resume(run_id, decision))

    return app
