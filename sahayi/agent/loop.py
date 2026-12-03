"""The agent loop.

  user message -> [model -> tool calls -> tool results -> model ...] -> final answer

run_turn() is a generator: it yields events as it goes (a tool is being called, its result, the final answer) so a UI can
show progress, and it records every model call and tool call in the traces table.
"""
from __future__ import annotations

import json
import uuid

from .. import db
from . import guardrails, prompts, tools
from .llm import LLMError, clean_blocks

HISTORY_LIMIT = 30


def new_session(con, role: str) -> str:
    sid = uuid.uuid4().hex[:12]
    con.execute("insert into sessions(id, role, created_at) values (?,?,?)", (sid, role, db.now_iso()))
    return sid


def load_messages(con, session_id: str) -> list[dict]:
    rows = db.rows(con, "select role, content_json from messages where session_id = ? order by idx", (session_id,))
    return [{"role": r["role"], "content": json.loads(r["content_json"])} for r in rows]


def _save(con, session_id: str, role: str, content) -> None:
    idx = db.one(con, "select coalesce(max(idx), -1) + 1 n from messages where session_id = ?", (session_id,))["n"]
    con.execute("insert into messages values (?,?,?,?,?)", (session_id, idx, role, json.dumps(content, ensure_ascii=False), db.now_iso()))


def _is_user_text(m: dict) -> bool:
    c = m["content"]
    return m["role"] == "user" and (isinstance(c, str) or any(b.get("type") == "text" for b in c))


def window(messages: list[dict], limit: int = HISTORY_LIMIT) -> list[dict]:
    """Keep the last few messages, starting at a user message so no tool call is separated from its result."""
    if len(messages) <= limit:
        return messages
    for i in range(len(messages) - limit, len(messages)):
        if _is_user_text(messages[i]):
            return messages[i:]
    last = max((i for i, m in enumerate(messages) if _is_user_text(m)), default=0)
    return messages[last:]


def _trace(con, sid, turn, kind, name, inp, out, ms, ok=True, tin=None, tout=None):
    con.execute("insert into traces(session_id, turn, kind, name, input_json, output_json, ms, tokens_in, tokens_out, ok, created_at) values (?,?,?,?,?,?,?,?,?,?,?)",
                (sid, turn, kind, name, db.dumps(guardrails.redact_deep(inp)), db.dumps(guardrails.redact_deep(out)), ms, tin, tout, int(ok), db.now_iso()))


class Agent:
    def __init__(self, llm, con, index, settings):
        self.llm, self.con, self.index, self.settings = llm, con, index, settings

    def run_turn(self, session_id: str, user_text: str):
        import time

        sess = db.one(self.con, "select * from sessions where id = ?", (session_id,))
        if not sess:
            yield {"type": "error", "message": "Unknown session."}
            return
        role = sess["role"]
        user_text = (user_text or "").strip()
        if not user_text:
            yield {"type": "error", "message": "Please type a message."}
            return
        turn = db.one(self.con, "select coalesce(max(turn), 0) + 1 n from traces where session_id = ?", (session_id,))["n"]
        ctx = tools.Ctx(self.con, self.index, self.settings, session_id, role, turn)

        if len(user_text) > guardrails.MAX_INPUT_CHARS:
            user_text = user_text[:guardrails.MAX_INPUT_CHARS]
            _trace(self.con, session_id, turn, "guard", "input_truncated", {}, {}, 0)
        if guardrails.looks_like_injection(user_text):
            _trace(self.con, session_id, turn, "guard", "possible_injection_in_user_message", {"text": user_text[:200]}, {}, 0)

        history = load_messages(self.con, session_id)
        _save(self.con, session_id, "user", [{"type": "text", "text": user_text}])
        messages = window(history) + [{"role": "user", "content": [{"type": "text", "text": user_text}]}]
        system = prompts.system_prompt(role, self.settings.shop_name, self.settings.today.strftime("%A %d %B %Y"))
        specs = tools.specs_for(role)
        seen_sources: set[str] = set()

        for step in range(self.settings.max_steps):
            t0 = time.perf_counter()
            try:
                resp = self.llm.complete(system, messages, specs)
            except LLMError as e:
                _trace(self.con, session_id, turn, "llm", "error", {}, {"error": str(e)}, int((time.perf_counter() - t0) * 1000), ok=False)
                yield {"type": "error", "message": "The assistant is unavailable right now. Please try again, or email care@nadanpantry.example."}
                return
            ms = int((time.perf_counter() - t0) * 1000)
            blocks = clean_blocks(resp.content)
            _trace(self.con, session_id, turn, "llm", getattr(self.llm, "name", "llm"), {"messages": len(messages), "step": step + 1},
                   {"stop_reason": resp.stop_reason, "text": resp.text[:300], "tool_calls": [b["name"] for b in resp.tool_uses]}, ms,
                   tin=resp.usage.get("input_tokens"), tout=resp.usage.get("output_tokens"))
            _save(self.con, session_id, "assistant", blocks)
            messages.append({"role": "assistant", "content": blocks})

            uses = [b for b in blocks if b["type"] == "tool_use"]
            if not uses:
                yield self._final(ctx, resp.text, seen_sources)
                return

            results = []
            for use in uses:
                yield {"type": "tool_call", "id": use["id"], "name": use["name"], "input": use["input"]}
                result, ok, tool_ms = tools.run_tool(ctx, use["name"], use["input"])
                if use["name"] == "search_knowledge" and ok:
                    seen_sources.update(r["source_id"] for r in result["results"])
                _trace(self.con, session_id, turn, "tool", use["name"], use["input"], result, tool_ms, ok=ok)
                for ev in ctx.events:
                    _trace(self.con, session_id, turn, "guard", ev["name"], ev, {}, 0)
                ctx.events.clear()
                yield {"type": "tool_result", "id": use["id"], "name": use["name"], "ok": ok, "ms": tool_ms, "summary": _summary(use["name"], result, ok)}
                results.append({"type": "tool_result", "tool_use_id": use["id"], "content": json.dumps(result, ensure_ascii=False), "is_error": not ok})
            _save(self.con, session_id, "user", results)
            messages.append({"role": "user", "content": results})

        # The model kept calling tools. Stop, and make sure a person sees the case.
        tools.handoff_to_human(ctx, {"reason": "agent step limit", "summary": f"The assistant could not finish within {self.settings.max_steps} steps. Last customer message: {user_text[:300]}"})
        _trace(self.con, session_id, turn, "guard", "step_limit_reached", {}, {}, 0, ok=False)
        yield self._final(ctx, "I could not finish that on my own, so I have passed it to the team. They will reply by email or phone on working days between 9 am and 6 pm.", set())

    def _final(self, ctx, text: str, seen: set[str]) -> dict:
        valid = {}
        for sid_ in guardrails.cited_ids(text):
            doc_id, _, ord_ = sid_.partition("#")
            row = db.one(self.con, """select d.title, c.heading, d.audience from kb_chunks c join kb_docs d on d.id = c.doc_id where c.doc_id = ? and c.ord = ?""", (doc_id, int(ord_)))
            if row and (row["audience"] == "public" or ctx.role == "staff"):
                if sid_ not in seen:
                    _trace(self.con, ctx.session_id, ctx.turn, "guard", "citation_not_retrieved_this_turn", {"source_id": sid_}, {}, 0)
                valid[sid_] = {"source_id": sid_, "title": row["title"], "section": row["heading"].split(" > ", 1)[-1]}
            else:
                _trace(self.con, ctx.session_id, ctx.turn, "guard", "invalid_citation_removed", {"source_id": sid_}, {}, 0, ok=False)
                text = text.replace(f"[{sid_}]", "")
        text = text.strip() or "Sorry, I could not put together an answer."
        return {"type": "final", "text": text, "citations": list(valid.values()), "turn": ctx.turn}


def _summary(name: str, result: dict, ok: bool) -> str:
    if not ok:
        return f"{result.get('error')}: {result.get('message', '')}"[:200]
    if name == "search_knowledge":
        return f"{len(result['results'])} passages, confidence {result['confidence']}: " + ", ".join(r["source_id"] for r in result["results"])
    if name == "lookup_order":
        return f"{result['order_id']} is {result['status']}"
    if name == "request_refund":
        return f"request #{result['approval_id']} for Rs {result['amount_rs']} is pending a human decision"
    if name == "request_cancellation":
        return result.get("status") or "waiting for the customer to confirm"
    if name == "check_stock":
        return "; ".join(f"{p['name']}: {p['availability']}" for p in result["products"])
    return "done"
