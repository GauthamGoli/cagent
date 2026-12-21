"""HTTP API. Phase 1 exposes a stateless compute endpoint and run persistence."""

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from cagent import __version__
from cagent.compute.packs.individual import compute_individual
from cagent.compute.runs import result_to_dict, save_run
from cagent.db.models import Entity
from cagent.facts import IndividualFacts
from cagent.periods import Period
from cagent.rules import RuleNotFound, default_registry


class ComputeRequest(BaseModel):
    fy_start_year: int
    facts: IndividualFacts


def create_app(session_factory=None) -> FastAPI:
    app = FastAPI(title="CAgent", version=__version__)

    def get_session():
        if session_factory is None:
            raise HTTPException(503, "Database not configured")
        with session_factory() as s:
            yield s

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


app = create_app()
