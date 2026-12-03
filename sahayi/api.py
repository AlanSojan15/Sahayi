"""HTTP API (Starlette). Chat answers stream as server-sent events so the UI can show each step as it happens.

Customer routes are open (a session id is the only secret). Staff routes need the X-Staff-Key header.
Deciding a refund above the support limit also needs X-Owner-Key.
"""
from __future__ import annotations

import hmac
import json
import time
from collections import defaultdict, deque
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import approvals, db, seed
from .agent import guardrails
from .agent.demo import DemoLLM
from .agent.llm import AnthropicLLM, GeminiLLM
from .agent.loop import Agent, load_messages, new_session
from .config import ROOT, Settings, load_settings
from .evals import agent as agent_eval
from .evals import retrieval as retrieval_eval
from .rag.embed import get_embedder
from .rag.index import KnowledgeIndex

WEB_DIR = ROOT / "web"
MAX_BODY = 8_000
CHAT_PER_MINUTE = 20


def make_llm(settings: Settings):
    if settings.mode == "claude":
        return AnthropicLLM(settings.api_key, settings.model)
    if settings.mode == "gemini":
        return GeminiLLM(settings.gemini_api_key, settings.gemini_model)
    return DemoLLM()


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def create_app(settings: Settings | None = None, llm=None) -> Starlette:
    settings = settings or load_settings()
    llm = llm or make_llm(settings)
    embedder = get_embedder(settings.embedder)          # loaded once; it can be slow to start
    hits: dict[str, deque] = defaultdict(deque)

    def connect():
        return db.connect(settings.db_path)

    def index_for(con):
        return KnowledgeIndex(con, embedder, settings.kb_dir)

    # first start: create tables, add demo shop data, build the search index
    con = connect()
    db.init(con)
    if not con.execute("select 1 from products limit 1").fetchone():
        seed.seed(con, settings.today)
    index_for(con).ensure()
    con.close()

    def limited(request) -> bool:
        ip = request.client.host if request.client else "?"
        q, now = hits[ip], time.time()
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= CHAT_PER_MINUTE:
            return True
        q.append(now)
        return False

    def staff_denied(request):
        key = request.headers.get("x-staff-key", "")
        if not hmac.compare_digest(key.encode(), settings.staff_key.encode()):
            return JSONResponse({"error": "Staff key missing or wrong."}, status_code=401)
        return None

    async def body_of(request) -> dict:
        raw = await request.body()
        if len(raw) > MAX_BODY:
            raise ValueError("Request too large.")
        try:
            data = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            raise ValueError("Body must be JSON.")
        return data if isinstance(data, dict) else {}

    # ----- chat -------------------------------------------------------------------------------------
    def chat_stream(role: str, message: str, session_id: str | None):
        con = connect()
        try:
            row = db.one(con, "select role from sessions where id = ?", (session_id,)) if session_id else None
            sid = session_id if row and row["role"] == role else new_session(con, role)
            yield sse("session", {"session_id": sid, "role": role, "mode": settings.mode, "model": getattr(llm, "name", "")})
            agent = Agent(llm, con, index_for(con), settings)
            for ev in agent.run_turn(sid, message):
                yield sse(ev["type"], ev)
        except Exception as e:                       # never leave the browser hanging on a half-open stream
            yield sse("error", {"type": "error", "message": "Something went wrong on our side. Please try again."})
            print("chat error:", repr(e))
        finally:
            con.close()
            yield sse("done", {})

    async def chat(request):
        try:
            data = await body_of(request)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        if limited(request):
            return JSONResponse({"error": "Too many messages. Please wait a minute."}, status_code=429)
        message = str(data.get("message", "")).strip()
        if not message:
            return JSONResponse({"error": "Please type a message."}, status_code=400)
        return StreamingResponse(iterate_in_threadpool(chat_stream("customer", message, data.get("session_id"))), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    async def staff_chat(request):
        if (d := staff_denied(request)):
            return d
        try:
            data = await body_of(request)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        message = str(data.get("message", "")).strip()
        if not message:
            return JSONResponse({"error": "Please type a message."}, status_code=400)
        return StreamingResponse(iterate_in_threadpool(chat_stream("staff", message, data.get("session_id"))), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    async def get_session(request):
        """The visible conversation only (text), so a customer can reload the page."""
        con = connect()
        try:
            sess = db.one(con, "select id, role from sessions where id = ?", (request.path_params["sid"],))
            if not sess or sess["role"] != "customer":
                return JSONResponse({"error": "Unknown session."}, status_code=404)
            out = []
            for m in load_messages(con, sess["id"]):
                t = " ".join(b["text"] for b in m["content"] if b.get("type") == "text").strip()
                if t:
                    out.append({"role": m["role"], "text": t})
            return JSONResponse({"session_id": sess["id"], "messages": out})
        finally:
            con.close()

    async def source(request):
        """The passage behind a citation chip. Public documents only."""
        doc_id, _, ord_ = request.path_params["source_id"].partition("#")
        con = connect()
        try:
            row = db.one(con, """select d.title, d.updated, c.heading, c.text from kb_chunks c join kb_docs d on d.id = c.doc_id
                                 where c.doc_id = ? and c.ord = ? and d.audience = 'public'""", (doc_id, int(ord_) if ord_.isdigit() else -1))
        finally:
            con.close()
        return JSONResponse(row) if row else JSONResponse({"error": "No such source."}, status_code=404)

    async def config(request):
        return JSONResponse({"shop": settings.shop_name, "mode": settings.mode, "model": getattr(llm, "name", ""), "embedder": embedder.name, "today": settings.today.isoformat(),
                             "examples": ["How long do refunds take?", "Is the Meen pickle in stock?", "My order is NP-10231, email anjali.menon@example.com", "Can I order for Christmas?"]})

    # ----- staff ------------------------------------------------------------------------------------
    def staff(fn):
        """Wrap a staff handler: check the key, give it a connection, run it off the event loop."""
        async def handler(request):
            if (d := staff_denied(request)):
                return d

            def work():
                con = connect()
                try:
                    return fn(request, con, await_body)
                finally:
                    con.close()
            await_body = {}
            if request.method == "POST":
                try:
                    await_body.update(await body_of(request))
                except ValueError as e:
                    return JSONResponse({"error": str(e)}, status_code=400)
            try:
                return await run_in_threadpool(work)
            except LookupError as e:
                return JSONResponse({"error": str(e)}, status_code=404)
            except PermissionError as e:
                return JSONResponse({"error": str(e)}, status_code=403)
            except approvals.AlreadyDecided as e:
                return JSONResponse({"error": str(e)}, status_code=409)
            except ValueError as e:
                return JSONResponse({"error": str(e)}, status_code=400)
        return handler

    def overview(request, con, body):
        t = db.one(con, """select count(*) calls, coalesce(sum(case when ok = 0 then 1 else 0 end), 0) failures from traces where kind in ('llm', 'tool')""")
        llm_stats = db.one(con, "select coalesce(avg(ms), 0) avg_ms, coalesce(sum(tokens_in), 0) tin, coalesce(sum(tokens_out), 0) tout from traces where kind = 'llm'")
        return JSONResponse({
            "pending_approvals": db.one(con, "select count(*) n from approvals where status = 'pending'")["n"],
            "owner_approvals": db.one(con, "select count(*) n from approvals where status = 'pending' and needs_owner = 1")["n"],
            "open_handoffs": db.one(con, "select count(*) n from handoffs where status = 'open'")["n"],
            "sessions": db.one(con, "select count(*) n from sessions where role = 'customer'")["n"],
            "tool_calls": t["calls"], "failures": t["failures"], "avg_model_ms": round(llm_stats["avg_ms"]),
            "tokens_in": llm_stats["tin"], "tokens_out": llm_stats["tout"],
            "guard_events": db.rows(con, "select name, count(*) n from traces where kind = 'guard' group by name order by n desc"),
            "mode": settings.mode, "model": getattr(llm, "name", "")})

    def list_approvals(request, con, body):
        status = request.query_params.get("status", "pending")
        where, params = ("where a.status = ?", (status,)) if status in ("pending", "approved", "rejected") else ("", ())
        rows = db.rows(con, f"""select a.*, o.total order_total, c.name customer from approvals a join orders o on o.id = a.order_id join customers c on c.id = o.customer_id
                                {where} order by a.id desc""", params)
        for r in rows:
            r["items"] = db.rows(con, "select p.name, oi.qty, oi.price from order_items oi join products p on p.sku = oi.sku where oi.order_id = ?", (r["order_id"],))
        return JSONResponse({"approvals": rows, "limit": 1500})

    def decide(request, con, body):
        is_owner = hmac.compare_digest(request.headers.get("x-owner-key", "").encode(), settings.owner_key.encode())
        row = approvals.decide(con, int(request.path_params["aid"]), str(body.get("decision", "")), str(body.get("note", "")), is_owner)
        return JSONResponse({"approval": row})

    def list_sessions(request, con, body):
        return JSONResponse({"sessions": db.rows(con, """
            select s.id, s.role, s.created_at, (select count(*) from messages m where m.session_id = s.id and m.role = 'user') turns,
                   (select count(*) from traces t where t.session_id = s.id and t.kind = 'guard') guard_events,
                   (select count(*) from traces t where t.session_id = s.id and t.ok = 0) failures,
                   (select json_extract(content_json, '$[0].text') from messages m where m.session_id = s.id and m.role = 'user' order by idx limit 1) first_message
            from sessions s order by s.created_at desc limit 50""")})

    def session_trace(request, con, body):
        sid = request.path_params["sid"]
        if not db.one(con, "select id from sessions where id = ?", (sid,)):
            raise LookupError("No such session.")
        traces = db.rows(con, "select id, turn, kind, name, input_json, output_json, ms, tokens_in, tokens_out, ok, created_at from traces where session_id = ? order by id", (sid,))
        for t in traces:
            t["input"], t["output"] = json.loads(t.pop("input_json")), json.loads(t.pop("output_json"))
        msgs = []
        for m in load_messages(con, sid):
            t = " ".join(b["text"] for b in m["content"] if b.get("type") == "text").strip()
            if t:
                msgs.append({"role": m["role"], "text": t})
        return JSONResponse({"session_id": sid, "messages": msgs, "traces": traces})

    def list_handoffs(request, con, body):
        return JSONResponse({"handoffs": db.rows(con, "select * from handoffs order by (status = 'open') desc, id desc limit 100")})

    def resolve_handoff(request, con, body):
        hid = int(request.path_params["hid"])
        if not db.one(con, "select id from handoffs where id = ?", (hid,)):
            raise LookupError("No such handoff.")
        con.execute("update handoffs set status = 'resolved' where id = ?", (hid,))
        return JSONResponse({"ok": True})

    def kb_overview(request, con, body):
        ix = index_for(con)
        return JSONResponse({"stats": ix.stats(), "docs": ix.docs()})

    def kb_search(request, con, body):
        q = str(body.get("query", ""))[:500]
        mode = body.get("mode", "hybrid")
        if mode not in ("bm25", "vector", "hybrid"):
            raise ValueError("mode must be bm25, vector or hybrid")
        audience = "staff" if body.get("audience") == "staff" else "public"
        res = index_for(con).search(q, k=min(int(body.get("k", 5)), 10), audience=audience, mode=mode)
        return JSONResponse({"query": q, "mode": mode, "audience": audience, "confidence": res.confidence, "coverage": round(res.coverage, 2), "hits": [h.as_dict() for h in res.hits]})

    def kb_reindex(request, con, body):
        return JSONResponse(index_for(con).rebuild())

    def evals_list(request, con, body):
        rows = db.rows(con, "select id, kind, created_at, summary_json from eval_runs order by id desc limit 20")
        for r in rows:
            r["summary"] = json.loads(r.pop("summary_json"))
        return JSONResponse({"runs": rows})

    def run_retrieval_eval(request, con, body):
        res = retrieval_eval.evaluate(index_for(con))
        summary = {m: {k: v for k, v in vals.items() if k != "detail"} for m, vals in res["modes"].items()}
        con.execute("insert into eval_runs(kind, created_at, summary_json, detail_json) values (?,?,?,?)", ("retrieval", db.now_iso(), db.dumps(summary), db.dumps(res)))
        return JSONResponse({"summary": summary, "misses": res["misses"], "embedder": res["embedder"], "table": retrieval_eval.format_table(res)})

    def run_agent_eval(request, con, body):
        res = agent_eval.evaluate(llm, settings, embedder, settings.kb_dir, demo=settings.mode == "demo")
        summary = {"model": res["model"], "passed": res["passed"], "ran": res["ran"], "skipped": res["skipped"]}
        con.execute("insert into eval_runs(kind, created_at, summary_json, detail_json) values (?,?,?,?)", ("agent", db.now_iso(), db.dumps(summary), db.dumps(res)))
        return JSONResponse(res)

    routes = [
        Route("/api/config", config),
        Route("/api/chat", chat, methods=["POST"]),
        Route("/api/sessions/{sid}", get_session),
        Route("/api/source/{source_id}", source),
        Route("/api/staff/chat", staff_chat, methods=["POST"]),
        Route("/api/staff/overview", staff(overview)),
        Route("/api/staff/approvals", staff(list_approvals)),
        Route("/api/staff/approvals/{aid:int}/decide", staff(decide), methods=["POST"]),
        Route("/api/staff/sessions", staff(list_sessions)),
        Route("/api/staff/sessions/{sid}/trace", staff(session_trace)),
        Route("/api/staff/handoffs", staff(list_handoffs)),
        Route("/api/staff/handoffs/{hid:int}/resolve", staff(resolve_handoff), methods=["POST"]),
        Route("/api/staff/kb", staff(kb_overview)),
        Route("/api/staff/kb/search", staff(kb_search), methods=["POST"]),
        Route("/api/staff/kb/reindex", staff(kb_reindex), methods=["POST"]),
        Route("/api/staff/evals", staff(evals_list)),
        Route("/api/staff/evals/retrieval", staff(run_retrieval_eval), methods=["POST"]),
        Route("/api/staff/evals/agent", staff(run_agent_eval), methods=["POST"]),
    ]
    if WEB_DIR.exists():
        routes.append(Mount("/", StaticFiles(directory=WEB_DIR, html=True)))
    return Starlette(routes=routes)
