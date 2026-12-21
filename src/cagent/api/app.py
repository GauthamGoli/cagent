"""HTTP API: the chat with the CA agent, the stateless engine endpoints, and run persistence."""

import json
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from cagent import __version__
from cagent.agent.case import CaseStore
from cagent.agent.loop import CAAgent, panel
from cagent.agent.uploads import Upload, UploadError, to_attachment
from cagent.compute.packs.individual import compute_individual
from cagent.compute.runs import result_to_dict, save_run
from cagent.db.models import Entity
from cagent.env import load_env
from cagent.facts import IndividualFacts, TaxpayerProfile
from cagent.periods import Period
from cagent.reconcile.ais import AISEntry, reconcile
from cagent.returns.itr1 import build_itr1
from cagent.rules import RuleNotFound, default_registry


class ComputeRequest(BaseModel):
    fy_start_year: int
    facts: IndividualFacts


class ITR1Request(BaseModel):
    facts: IndividualFacts
    profile: TaxpayerProfile
    regime: str | None = None


class AISRequest(BaseModel):
    facts: IndividualFacts
    ais: list[AISEntry]


class ChatMessage(BaseModel):
    text: str = ""
    files: list[Upload] = []


WEB = Path(__file__).parent.parent / "web"


def create_app(session_factory=None, store: CaseStore | None = None, agent: CAAgent | None = None) -> FastAPI:
    app = FastAPI(title="CAgent", version=__version__)
    state: dict = {"store": store, "agent": agent or CAAgent()}

    def cases() -> CaseStore:
        if state["store"] is None:
            state["store"] = CaseStore()
        return state["store"]

    def load(case_id: str):
        try:
            return cases().get(case_id)
        except KeyError as e:
            raise HTTPException(404, "Unknown case") from e

    def get_session():
        if session_factory is None:
            raise HTTPException(503, "Database not configured")
        with session_factory() as s:
            yield s

    @app.get("/", response_class=HTMLResponse)
    def chat_page():
        return (WEB / "chat.html").read_text()

    @app.get("/form", response_class=HTMLResponse)
    def form_page():
        return (WEB / "form.html").read_text()

    @app.post("/cases")
    def new_case():
        return {"id": cases().new().id}

    @app.get("/cases/{case_id}")
    def get_case(case_id: str):
        case = load(case_id)
        return {"id": case.id, "transcript": case.transcript, "panel": panel(case)}

    @app.post("/cases/{case_id}/messages")
    def send(case_id: str, msg: ChatMessage):
        case = load(case_id)
        try:
            blocks = [to_attachment(f) for f in msg.files]
        except UploadError as e:
            raise HTTPException(422, str(e)) from e
        if not msg.text.strip() and not blocks:
            raise HTTPException(422, "Empty message")

        def events():
            try:
                for ev in state["agent"].turn(case, msg.text, blocks, [f.name for f in msg.files]):
                    yield json.dumps(ev, default=str) + "\n"
            finally:
                cases().save(case)

        return StreamingResponse(events(), media_type="application/x-ndjson")

    @app.get("/cases/{case_id}/itr1.json")
    def download_itr1(case_id: str):
        case = load(case_id)
        if case.itr1 is None:
            raise HTTPException(404, "No ITR-1 prepared yet")
        return JSONResponse(case.itr1, headers={"Content-Disposition": 'attachment; filename="ITR1_AY2026-27.json"'})

    @app.get("/health")
    def health():
        return {"status": "ok", "version": __version__}

    @app.get("/rules")
    def rules():
        return {"rules": default_registry().rule_ids()}

    @app.post("/compute/individual")
    def compute(req: ComputeRequest):
        try:
            result = compute_individual(req.facts, Period.financial_year(req.fy_start_year), default_registry())
        except RuleNotFound as e:
            raise HTTPException(422, str(e)) from e
        return result_to_dict(result)

    @app.post("/returns/itr1")
    def itr1(req: ITR1Request):
        """Build an ITR-1 JSON for AY 2026-27 and validate it against the official schema."""
        from cagent.compute.packs.individual import Regime

        result = compute_individual(req.facts, Period.financial_year(2025), default_registry())
        draft = build_itr1(req.facts, req.profile, result, Regime(req.regime) if req.regime else None)
        return {
            "regime": draft.regime.value,
            "valid": draft.valid,
            "schema_errors": draft.schema_errors,
            "warnings": draft.warnings,
            "itr": draft.payload,
        }

    @app.post("/reconcile/ais")
    def ais(req: AISRequest):
        return {
            "mismatches": [
                {
                    "area": m.area,
                    "reported": str(m.reported),
                    "per_ais": str(m.per_ais),
                    "difference": str(m.difference),
                    "severity": m.severity.value,
                    "suggestion": m.suggestion,
                }
                for m in reconcile(req.facts, req.ais)
            ]
        }

    @app.post("/entities/{entity_id}/runs")
    def run_and_save(entity_id: str, req: ComputeRequest, session: Session = Depends(get_session)):
        if session.get(Entity, entity_id) is None:
            raise HTTPException(404, "Unknown entity")
        try:
            result = compute_individual(req.facts, Period.financial_year(req.fy_start_year), default_registry())
        except RuleNotFound as e:
            raise HTTPException(422, str(e)) from e
        run = save_run(session, entity_id, req.facts, result)
        session.commit()
        return {"run_id": run.id} | result_to_dict(result)

    return app


load_env()
app = create_app()
