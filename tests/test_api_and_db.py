from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from cagent.api.app import create_app
from cagent.db.models import ComputationRun, Entity, Tenant, TraceRow
from cagent.db.session import create_schema, make_session_factory

FACTS = {"date_of_birth": "1990-06-15", "salary": {"gross_salary": "1500000", "basic_plus_da": "750000"}}


def make_client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    create_schema(engine)
    factory = make_session_factory(engine)
    with factory() as s:
        t = Tenant(name="Self", kind="individual")
        s.add(t)
        s.flush()
        e = Entity(tenant_id=t.id, pan="ABCDE1234F", name="Test", status="individual",
                   date_of_birth=date(1990, 6, 15))
        s.add(e)
        s.commit()
        entity_id = e.id
    return TestClient(create_app(factory)), factory, entity_id


def test_compute_endpoint():
    client, _, _ = make_client()
    r = client.post("/compute/individual", json={"fy_start_year": 2025, "facts": FACTS})
    assert r.status_code == 200
    body = r.json()
    assert body["recommended_regime"] == "new"
    assert body["new"]["total_tax_liability"] == "97500"


def test_unknown_period_is_422():
    client, _, _ = make_client()
    r = client.post("/compute/individual", json={"fy_start_year": 2026, "facts": FACTS})
    assert r.status_code == 422


def test_run_is_persisted_with_trace():
    client, factory, entity_id = make_client()
    r = client.post(f"/entities/{entity_id}/runs", json={"fy_start_year": 2025, "facts": FACTS})
    assert r.status_code == 200
    with factory() as s:
        run = s.scalars(select(ComputationRun)).one()
        assert run.act == "IT1961"
        assert "slabs.new_regime@v1 (IT1961 s.115BAC(1A))" in run.rule_versions
        assert s.scalars(select(TraceRow).where(TraceRow.run_id == run.id)).first() is not None


def test_itr1_endpoint_returns_valid_return():
    import json
    from pathlib import Path

    client, _, _ = make_client()
    ex = Path(__file__).parent.parent / "examples"
    body = {"facts": json.loads((ex / "facts.json").read_text()),
            "profile": json.loads((ex / "profile.json").read_text())}
    r = client.post("/returns/itr1", json=body)
    assert r.status_code == 200
    assert r.json()["valid"] is True
