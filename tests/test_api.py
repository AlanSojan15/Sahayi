import json

import pytest

import socket
import threading
import time

import requests
import uvicorn

from sahayi import api, db
from sahayi.agent.llm import ScriptedLLM, call, text


def parse_sse(body: str) -> list[tuple[str, dict]]:
    out = []
    for block in body.strip().split("\n\n"):
        lines = dict(l.split(": ", 1) for l in block.splitlines() if ": " in l)
        out.append((lines["event"], json.loads(lines["data"])))
    return out


class Client:
    """Talks to a real server over HTTP, so streaming is tested the way a browser sees it."""

    def __init__(self, base):
        self.base, self.s = base, requests.Session()

    def _call(self, method, path, json=None, content=None, headers=None):
        return self.s.request(method, self.base + path, json=json, data=content, headers=headers, timeout=30)

    def get(self, path, headers=None):
        return self._call("GET", path, headers=headers)

    def post(self, path, json=None, content=None, headers=None):
        return self._call("POST", path, json=json, content=content, headers=headers)


@pytest.fixture
def client(settings):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(api.create_app(settings), host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield Client(f"http://127.0.0.1:{port}")
    server.should_exit = True
    thread.join(timeout=5)


STAFF = {"X-Staff-Key": "k"}


def test_config_says_which_mode_is_running(client):
    c = client.get("/api/config").json()
    assert c["mode"] == "demo" and "demo" in c["model"] and c["embedder"].startswith("hash")


def test_chat_streams_steps_then_an_answer(client):
    r = client.post("/api/chat", json={"message": "How long do refunds take?"})
    assert r.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(r.text)
    assert [e for e, _ in events] == ["session", "tool_call", "tool_result", "final", "done"]
    sid = events[0][1]["session_id"]
    assert events[3][1]["citations"]
    again = parse_sse(client.post("/api/chat", json={"message": "hello", "session_id": sid}).text)
    assert again[0][1]["session_id"] == sid                       # the same conversation continues
    hist = client.get(f"/api/sessions/{sid}").json()["messages"]
    assert [m["role"] for m in hist] == ["user", "assistant", "user", "assistant"] and "tool" not in json.dumps(hist)


def test_bad_chat_requests(client):
    assert client.post("/api/chat", json={"message": "  "}).status_code == 400
    assert client.post("/api/chat", content=b"not json", headers={"Content-Type": "application/json"}).status_code == 400
    assert client.post("/api/chat", content=json.dumps({"message": "x" * 9000})).status_code == 400
    assert client.get("/api/sessions/nope").status_code == 404


def test_chat_is_rate_limited(client):
    codes = [client.post("/api/chat", json={"message": "hi"}).status_code for _ in range(api.CHAT_PER_MINUTE + 3)]
    assert codes[:api.CHAT_PER_MINUTE] == [200] * api.CHAT_PER_MINUTE and codes[-1] == 429


def test_a_customer_session_cannot_be_used_on_the_staff_chat(client):
    sid = parse_sse(client.post("/api/chat", json={"message": "hi"}).text)[0][1]["session_id"]
    assert client.post("/api/staff/chat", json={"message": "sales this week", "session_id": sid}).status_code == 401
    ev = parse_sse(client.post("/api/staff/chat", json={"message": "sales this week", "session_id": sid}, headers=STAFF).text)
    assert ev[0][1]["session_id"] != sid and ev[0][1]["role"] == "staff"


@pytest.mark.parametrize("path", ["/api/staff/overview", "/api/staff/approvals", "/api/staff/sessions", "/api/staff/handoffs", "/api/staff/kb", "/api/staff/evals"])
def test_staff_routes_need_the_key(client, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"X-Staff-Key": "wrong"}).status_code == 401
    assert client.get(path, headers=STAFF).status_code == 200


def make_refund(client, order="NP-10231", contact="anjali.menon@example.com", item="kadumanga pickle"):
    client.post("/api/chat", json={"message": f"{order} {contact}"})      # a throwaway verification, new session each time
    sid = parse_sse(client.post("/api/chat", json={"message": f"{order} {contact}"}).text)[0][1]["session_id"]
    client.post("/api/chat", json={"message": f"my {item} was damaged, photo attached", "session_id": sid})


def test_staff_decide_flow_and_owner_limit(client, settings):
    make_refund(client)
    pending = client.get("/api/staff/approvals", headers=STAFF).json()["approvals"]
    assert len(pending) == 1 and pending[0]["amount"] == 360 and pending[0]["items"]
    aid = pending[0]["id"]
    assert client.post(f"/api/staff/approvals/{aid}/decide", json={"decision": "maybe"}, headers=STAFF).status_code == 400
    assert client.post("/api/staff/approvals/999/decide", json={"decision": "approve"}, headers=STAFF).status_code == 404
    ok = client.post(f"/api/staff/approvals/{aid}/decide", json={"decision": "approve", "note": "photo checked"}, headers=STAFF)
    assert ok.status_code == 200 and ok.json()["approval"]["status"] == "approved"
    assert client.post(f"/api/staff/approvals/{aid}/decide", json={"decision": "reject"}, headers=STAFF).status_code == 409   # cannot change a decision

    con = db.connect(settings.db_path)
    con.execute("insert into approvals(session_id, order_id, kind, amount, reason, evidence, status, needs_owner, created_at) values ('s','NP-10231','refund',2000,'r','e','pending',1,'now')")
    big = con.execute("select max(id) from approvals").fetchone()[0]
    con.close()
    assert client.post(f"/api/staff/approvals/{big}/decide", json={"decision": "approve"}, headers=STAFF).status_code == 403
    owner = client.post(f"/api/staff/approvals/{big}/decide", json={"decision": "approve"}, headers={**STAFF, "X-Owner-Key": "owner-demo"})
    assert owner.status_code == 200


def test_trace_view_shows_every_step_and_hides_personal_details(client):
    sid = parse_sse(client.post("/api/chat", json={"message": "NP-10231 anjali.menon@example.com"}).text)[0][1]["session_id"]
    t = client.get(f"/api/staff/sessions/{sid}/trace", headers=STAFF).json()
    assert [x["kind"] for x in t["traces"]] == ["llm", "tool", "llm"]
    assert "anjali.menon@example.com" not in json.dumps(t["traces"])
    assert client.get("/api/staff/sessions/nope/trace", headers=STAFF).status_code == 404
    assert any(s["id"] == sid for s in client.get("/api/staff/sessions", headers=STAFF).json()["sessions"])


def test_handoffs_can_be_resolved(client):
    sid = parse_sse(client.post("/api/chat", json={"message": "What is the capital of France?"}).text)[0][1]["session_id"]
    client.post("/api/chat", json={"message": "yes please", "session_id": sid})
    h = client.get("/api/staff/handoffs", headers=STAFF).json()["handoffs"]
    assert len(h) == 1 and h[0]["status"] == "open"
    assert client.post(f"/api/staff/handoffs/{h[0]['id']}/resolve", headers=STAFF).status_code == 200
    assert client.get("/api/staff/handoffs", headers=STAFF).json()["handoffs"][0]["status"] == "resolved"


def test_retrieval_playground_respects_audience(client):
    q = {"query": "what can support staff approve", "k": 3}
    pub = client.post("/api/staff/kb/search", json={**q, "audience": "public"}, headers=STAFF).json()
    assert all(h["audience"] == "public" for h in pub["hits"])
    internal = client.post("/api/staff/kb/search", json={**q, "audience": "staff"}, headers=STAFF).json()
    assert internal["hits"][0]["doc_id"] == "internal-refund-playbook"
    assert client.post("/api/staff/kb/search", json={"query": "x", "mode": "magic"}, headers=STAFF).status_code == 400


def test_eval_runs_are_stored(client):
    r = client.post("/api/staff/evals/retrieval", headers=STAFF).json()
    assert r["summary"]["hybrid"]["hit@3"] >= 0.85
    a = client.post("/api/staff/evals/agent", headers=STAFF).json()
    assert a["passed"] == a["ran"] and a["skipped"] == 1
    assert [x["kind"] for x in client.get("/api/staff/evals", headers=STAFF).json()["runs"]] == ["agent", "retrieval"]


def test_overview_counts(client):
    make_refund(client)
    o = client.get("/api/staff/overview", headers=STAFF).json()
    assert o["pending_approvals"] == 1 and o["tool_calls"] > 0 and o["mode"] == "demo"


def test_citation_source_is_public_only(client):
    ok = client.get("/api/source/returns-and-refunds%231").json()
    assert ok["title"] and "text" in ok
    assert client.get("/api/source/internal-refund-playbook%230").status_code == 404
    assert client.get("/api/source/nonsense").status_code == 404
