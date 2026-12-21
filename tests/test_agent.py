"""The CA agent loop, run against a scripted stand-in for Claude (no network)."""

import base64
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from anthropic.types.beta import BetaMessage, BetaTextBlock, BetaToolUseBlock
from fastapi.testclient import TestClient

from cagent.agent.backends import ClaudeBackend, OpenRouterBackend
from cagent.agent.case import Case, CaseStore, deep_merge
from cagent.agent.loop import CAAgent
from cagent.agent.tools import record_facts
from cagent.api.app import create_app

PROFILE = json.loads(Path("examples/profile.json").read_text())


def msg(*blocks, stop="end_turn"):
    return BetaMessage.model_construct(
        id="m", type="message", role="assistant", model="claude-opus-5-5", content=list(blocks), stop_reason=stop
    )


def text(t):
    return BetaTextBlock.model_construct(type="text", text=t)


def tool(name, args, id="t1"):
    return BetaToolUseBlock.model_construct(type="tool_use", id=id, name=name, input=args)


class FakeStream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        for b in self.message.content:
            if b.type == "text":
                yield SimpleNamespace(type="text", text=b.text)

    def get_final_message(self):
        return self.message


class FakeClient:
    """Plays back a fixed list of assistant messages and records every request."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kw):
        self.requests.append(json.loads(json.dumps(kw["messages"], default=str)))
        assert kw["model"] == "claude-opus-5-5"
        assert kw["fallbacks"] == "default"
        return FakeStream(self.script.pop(0))


SALARY = {
    "date_of_birth": "1990-06-15",
    "salary": {"gross_salary": "1800000", "basic_plus_da": "900000", "hra_received": "360000",
               "rent_paid": "420000", "rented_city": "Bengaluru", "professional_tax": "2400"},
    "tax_paid": {"salary_tds": [{"employer": {"tan": "BLRA12345B", "name": "Acme Ltd"},
                                 "income_chargeable": "1725000", "tds": "150000"}]},
}


def test_deep_merge():
    assert deep_merge({"a": {"b": 1, "c": 2}, "l": [1]}, {"a": {"b": 5, "c": None}, "l": [2]}) == {
        "a": {"b": 5}, "l": [2]}


def test_record_facts_rejects_bad_values():
    case = Case(id="x")
    out = record_facts(case, facts={"salary": {"gross_salary": "-5"}}, source="test")
    assert out["saved"] is False and case.facts == {}


def test_turn_records_computes_and_answers():
    case = Case(id="x")
    client = FakeClient([
        msg(text("Let me note your salary."), tool("record_facts", {"facts": SALARY, "source": "Form 16"}, "t1"),
            stop="tool_use"),
        msg(tool("compute_tax", {}, "t2"), stop="tool_use"),
        msg(text("The new regime is better for you.")),
    ])
    agent = CAAgent(ClaudeBackend(client=client), today=date(2026, 12, 21))
    events = list(agent.turn(case, "Here is my Form 16"))

    kinds = [e["t"] for e in events]
    assert kinds[-1] == "done"
    assert "Running the numbers" in [e["v"] for e in events if e["t"] == "status"]
    assert case.summary["recommended_regime"] in ("new", "old")
    assert case.summary["new"]["net_payable"] == case.summary["new"]["net_payable"].lstrip("+")
    # The conversation alternates correctly and every tool_use got a result.
    roles = [m["role"] for m in case.messages]
    assert roles == ["user", "assistant", "user", "assistant", "user", "assistant"]
    results = case.messages[2]["content"]
    assert results[0]["tool_use_id"] == "t1" and results[0]["is_error"] is False
    assert case.transcript[-1] == {"role": "assistant",
                                   "text": "Let me note your salary.\n\nThe new regime is better for you."}
    # Final request carried the full history.
    assert len(client.requests[-1]) == 5


def test_refusal_drops_the_turn():
    case = Case(id="x")
    agent = CAAgent(ClaudeBackend(client=FakeClient([msg(stop="refusal")])))
    list(agent.turn(case, "hello"))
    assert case.messages == []
    assert "can't help" in case.transcript[-1]["text"]


def test_api_error_is_shown_and_message_forgotten():
    class Boom(FakeClient):
        def _stream(self, **kw):
            raise RuntimeError("network down")

    case = Case(id="x")
    events = list(CAAgent(ClaudeBackend(client=Boom([]))).turn(case, "hi"))
    assert any(e["t"] == "error" for e in events)
    assert case.messages == []


def test_prepare_itr1_through_chat_and_download(tmp_path):
    facts = SALARY | {"pan": PROFILE["pan"], "filing_date": "2026-12-21"}
    client = FakeClient([
        msg(tool("record_facts", {"facts": facts, "profile": PROFILE, "source": "client"}, "a"), stop="tool_use"),
        msg(tool("prepare_itr1", {}, "b"), stop="tool_use"),
        msg(text("Your ITR-1 is ready to download.")),
    ])
    app = create_app(store=CaseStore(tmp_path), agent=CAAgent(ClaudeBackend(client=client)))
    http = TestClient(app)
    assert "Your CA" in http.get("/").text
    assert http.get("/form").status_code == 200
    case_id = http.post("/cases").json()["id"]
    pdf = base64.b64encode(b"%PDF-1.4 fake").decode()
    r = http.post(f"/cases/{case_id}/messages",
                  json={"text": "file it", "files": [{"name": "form16.pdf", "type": "application/pdf", "data": pdf}]})
    events = [json.loads(line) for line in r.text.splitlines()]
    tool_results = client.requests[1][-1]["content"]
    assert json.loads(tool_results[0]["content"])["saved"] is True, tool_results
    assert events[-2]["v"]["itr1_ready"] is True, client.requests[-1][-1]
    first_user = client.requests[0][0]["content"]
    assert first_user[0]["type"] == "document" and first_user[0]["title"] == "form16.pdf"

    saved = http.get(f"/cases/{case_id}").json()
    assert saved["transcript"][0]["files"] == ["form16.pdf"]
    itr = http.get(f"/cases/{case_id}/itr1.json")
    assert itr.status_code == 200 and "ITR1" in itr.json()["ITR"]


def test_rejects_encrypted_pdf(tmp_path):
    http = TestClient(create_app(store=CaseStore(tmp_path), agent=CAAgent(ClaudeBackend(client=FakeClient([])))))
    case_id = http.post("/cases").json()["id"]
    pdf = base64.b64encode(b"%PDF-1.7 /Encrypt 5 0 R").decode()
    r = http.post(f"/cases/{case_id}/messages",
                  json={"text": "", "files": [{"name": "ais.pdf", "type": "application/pdf", "data": pdf}]})
    assert r.status_code == 422 and "password" in r.json()["detail"]


# ---------- OpenRouter ----------

def openrouter(replies, seen):
    import httpx

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        assert request.headers["Authorization"] == "Bearer k"
        return httpx.Response(200, json=replies.pop(0))

    return OpenRouterBackend(api_key="k", http=httpx.Client(transport=httpx.MockTransport(handler)))


def or_msg(content=None, calls=(), finish="stop", reasoning=None):
    m = {"role": "assistant", "content": content}
    if calls:
        m["tool_calls"] = [{"id": i, "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
                           for i, n, a in calls]
    if reasoning:
        m["reasoning_details"] = reasoning
    return {"choices": [{"message": m, "finish_reason": finish}]}


def test_openrouter_turn_with_pdf_and_tools():
    seen = []
    backend = openrouter([
        or_msg("Noting your salary.", [("c1", "record_facts", {"facts": SALARY, "source": "Form 16"})],
               "tool_calls", reasoning=[{"type": "reasoning.encrypted", "data": "sig"}]),
        or_msg(None, [("c2", "compute_tax", {})], "tool_calls"),
        or_msg("The new regime is better."),
    ], seen)
    assert backend.model == "google/gemini-4-neon"
    case = Case(id="x")
    pdf = {"kind": "pdf", "name": "f16.pdf", "media_type": "application/pdf", "data": "JVBERi0="}
    events = list(CAAgent(backend).turn(case, "Here you go", [pdf], ["f16.pdf"]))
    assert events[-1]["t"] == "done" and case.summary is not None

    first = seen[0]
    assert first["model"] == "google/gemini-4-neon"
    assert first["messages"][0]["role"] == "system"
    assert first["messages"][1]["content"][0] == {
        "type": "file", "file": {"filename": "f16.pdf", "file_data": "data:application/pdf;base64,JVBERi0="}}
    assert {t["function"]["name"] for t in first["tools"]} == {
        "record_facts", "compute_tax", "get_working", "prepare_itr1"}
    # The second call carries the assistant turn back with its reasoning details, then the tool result.
    second = seen[1]["messages"]
    assert second[2]["reasoning_details"] == [{"type": "reasoning.encrypted", "data": "sig"}]
    assert second[3]["role"] == "tool" and second[3]["tool_call_id"] == "c1"
    assert json.loads(second[3]["content"])["saved"] is True
    assert case.transcript[-1]["text"] == "Noting your salary.\n\nThe new regime is better."


def test_openrouter_without_key_explains():
    case = Case(id="x")
    events = list(CAAgent(OpenRouterBackend(api_key="")).turn(case, "hi"))
    err = next(e for e in events if e["t"] == "error")
    assert "OPENROUTER_API_KEY" in err["v"]
    assert case.messages == []


def test_openrouter_out_of_credit():
    import httpx

    http = httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(402, json={"error": {"message": "Insufficient credits"}})))
    events = list(CAAgent(OpenRouterBackend(api_key="k", http=http)).turn(Case(id="x"), "hi"))
    assert "out of credit" in next(e for e in events if e["t"] == "error")["v"]


def test_switching_backend_carries_the_file():
    case = Case(id="x", facts={"date_of_birth": "1990-06-15"}, messages=[{"role": "user", "content": "old"}],
                backend="claude:claude-opus-5-5")
    seen = []
    list(CAAgent(openrouter([or_msg("Hello again.")], seen)).turn(case, "hi"))
    user = seen[0]["messages"][1]["content"][-1]["text"]
    assert "switched systems" in user and "1990-06-15" in user
    assert case.backend == "openrouter:google/gemini-4-neon"
