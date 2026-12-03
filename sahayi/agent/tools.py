"""The tools the agent can call.

Each tool is a plain function plus a JSON schema the model sees. Everything that matters for safety happens here, in code:
  - roles: customers and staff get different tool lists
  - verification: customers must prove an order is theirs (order number + email or phone) before any other order tool works
  - policy: refund windows, evidence, amounts, duplicates and cancellation rules are checked here, not in the prompt
  - approval: the agent can only REQUEST a refund. A human approves it in the staff console.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable

from .. import db
from . import guardrails

OWNER_LIMIT = 1500            # refunds above this need the owner (see the internal playbook)
MAX_VERIFY_FAILURES = 5
REPORT_WINDOW_DAYS = {"damaged": 2, "wrong_item": 2, "missing_item": 2, "spoiled": 7}


@dataclass
class Ctx:
    con: object
    index: object
    settings: object
    session_id: str
    role: str                                   # customer | staff
    turn: int = 0
    events: list = field(default_factory=list)  # guard events collected during a turn

    @property
    def today(self) -> date:
        return self.settings.today

    def verified(self) -> list[str]:
        row = db.one(self.con, "select verified_json from sessions where id = ?", (self.session_id,))
        return json.loads(row["verified_json"]) if row else []

    def add_verified(self, order_id: str) -> None:
        ids = self.verified()
        if order_id not in ids:
            self.con.execute("update sessions set verified_json = ? where id = ?", (json.dumps(ids + [order_id]), self.session_id))


class ToolError(Exception):
    """An error the model can read and act on (ask for the missing detail, explain the policy)."""

    def __init__(self, code: str, message: str, **extra):
        super().__init__(message)
        self.code, self.message, self.extra = code, message, extra


@dataclass
class Tool:
    name: str
    description: str
    schema: dict
    fn: Callable[[Ctx, dict], dict]
    roles: tuple[str, ...] = ("customer", "staff")
    writes: bool = False

    def api_spec(self) -> dict:
        return {"name": self.name, "description": self.description, "input_schema": self.schema}


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


def validate(schema: dict, args: dict) -> dict:
    """Check arguments against the tool's schema. Small on purpose: required keys, basic types, enums."""
    if not isinstance(args, dict):
        raise ToolError("bad_arguments", "Arguments must be an object.")
    props = schema.get("properties", {})
    out = {}
    for key in schema.get("required", []):
        if key not in args or args[key] in (None, ""):
            raise ToolError("missing_argument", f"Missing required argument: {key}.")
    for key, value in args.items():
        spec = props.get(key)
        if spec is None:
            continue                                # unknown keys are dropped, never passed on
        t = spec.get("type")
        ok = {"string": isinstance(value, str), "integer": isinstance(value, int) and not isinstance(value, bool),
              "boolean": isinstance(value, bool), "array": isinstance(value, list)}.get(t, True)
        if not ok:
            raise ToolError("bad_argument", f"Argument {key} must be of type {t}.")
        if "enum" in spec and value not in spec["enum"]:
            raise ToolError("bad_argument", f"Argument {key} must be one of {spec['enum']}.")
        if t == "string" and len(value) > 600:
            raise ToolError("bad_argument", f"Argument {key} is too long.")
        out[key] = value
    return out


# ----- helpers -------------------------------------------------------------------------------------

def _load_order(ctx: Ctx, order_id: str) -> dict:
    order = db.one(ctx.con, """select o.*, c.name as customer_name, c.email, c.phone from orders o join customers c on c.id = o.customer_id
                               where o.id = ?""", (order_id.strip().upper(),))
    if not order:
        raise ToolError("not_found", "No order matches that number and contact details.")
    return order


def _require_access(ctx: Ctx, order_id: str) -> dict:
    order = _load_order(ctx, order_id)
    if ctx.role == "customer" and order["id"] not in ctx.verified():
        raise ToolError("not_verified", "This order has not been verified in this chat. Ask for the order number and the email or phone number used, then call lookup_order.")
    return order


def _order_view(ctx: Ctx, o: dict) -> dict:
    items = db.rows(ctx.con, "select p.sku, p.name, oi.qty, oi.price from order_items oi join products p on p.sku = oi.sku where oi.order_id = ?", (o["id"],))
    ship = db.one(ctx.con, "select * from shipments where order_id = ?", (o["id"],))
    view = {"order_id": o["id"], "status": o["status"], "placed_on": o["created_at"], "total_rs": o["total"], "shipping_rs": o["shipping"],
            "payment": o["payment"], "city": o["city"], "items": items,
            "cancellable": o["status"] in ("placed", "packing")}
    if ctx.role == "staff":
        view.update(customer=o["customer_name"], email=o["email"], phone=o["phone"])
    if o["delivered_at"]:
        d = date.fromisoformat(o["delivered_at"])
        view["delivered_on"] = o["delivered_at"]
        view["days_since_delivery"] = (ctx.today - d).days
        view["damage_report_window_open"] = (ctx.today - d).days <= REPORT_WINDOW_DAYS["damaged"]
    if ship:
        events = json.loads(ship["events_json"])
        view["shipment"] = {"carrier": ship["carrier"], "tracking_no": ship["tracking_no"], "status": ship["status"], "eta": ship["eta"],
                            "late": bool(ship["eta"] and date.fromisoformat(ship["eta"]) < ctx.today and o["status"] == "shipped"),
                            "recent_events": events[-3:]}
    return view


# ----- customer and staff tools --------------------------------------------------------------------

def search_knowledge(ctx: Ctx, a: dict) -> dict:
    res = ctx.index.search(a["query"], k=min(int(a.get("top_k", 4)), 6), audience="staff" if ctx.role == "staff" else "public")
    results = []
    for h in res.hits:
        text = h.text
        if guardrails.looks_like_injection(text):
            ctx.events.append({"name": "injection_in_document", "source_id": h.source_id})
            text = "[removed: this passage contained text that looked like instructions]"
        results.append({"source_id": h.source_id, "title": h.title, "section": h.heading.split(" > ", 1)[-1], "updated": h.updated, "text": text})
    out = {"confidence": res.confidence, "results": results}
    if res.confidence == "low":
        out["note"] = "Low confidence: these passages may not answer the question. Say you do not know and offer handoff_to_human instead of guessing."
    return out


def lookup_order(ctx: Ctx, a: dict) -> dict:
    if ctx.role == "staff":
        return _order_view(ctx, _load_order(ctx, a["order_id"]))
    failures = db.one(ctx.con, "select count(*) n from traces where session_id = ? and name = 'lookup_order' and ok = 0", (ctx.session_id,))["n"]
    if failures >= MAX_VERIFY_FAILURES:
        raise ToolError("locked", "Too many failed attempts in this chat. Offer handoff_to_human.")
    order = _load_order(ctx, a["order_id"])
    if not guardrails.contact_matches(a.get("contact", ""), order["email"], order["phone"]):
        raise ToolError("not_found", "No order matches that number and contact details.")   # same message either way: do not leak which part was wrong
    ctx.add_verified(order["id"])
    return _order_view(ctx, order)


def check_stock(ctx: Ctx, a: dict) -> dict:
    terms = [t for t in re.findall(r"[a-z]+", a["product"].lower()) if len(t) > 2]
    if not terms:
        raise ToolError("bad_argument", "Name a product.")
    rows = db.rows(ctx.con, "select p.sku, p.name, p.price, p.unit, s.qty, s.restock_date from products p join stock s on s.sku = p.sku")
    # Score each product by how many of the asked words appear in its name, and keep only the best matches,
    # so "meen pickle" finds the fish pickle and not every pickle.
    scored = []
    for r in rows:
        name_words = re.findall(r"[a-z]+", r["name"].lower())
        score = sum(1 for t in terms if any(w.startswith(t) or t.startswith(w) for w in name_words))
        if score:
            scored.append((score, r))
    best = max((s for s, _ in scored), default=0)
    found = []
    for score, r in scored:
        if score == best:
            if ctx.role == "staff":
                avail = f"{r['qty']} in stock"
            else:
                avail = "out of stock" if r["qty"] == 0 else f"only {r['qty']} left" if r["qty"] <= 10 else "in stock"
            found.append({"name": r["name"], "unit": r["unit"], "price_rs": r["price"], "availability": avail, "restock_date": r["restock_date"]})
    if not found:
        raise ToolError("not_found", "No product matches that name.")
    return {"products": found}


def request_refund(ctx: Ctx, a: dict) -> dict:
    order = _require_access(ctx, a["order_id"])
    reason = a["reason_type"]
    if order["status"] != "delivered" or not order["delivered_at"]:
        raise ToolError("not_eligible", f"This order is {order['status']}, not delivered, so a refund request is not possible yet.")
    days = (ctx.today - date.fromisoformat(order["delivered_at"])).days
    window = REPORT_WINDOW_DAYS[reason]
    if days > window:
        raise ToolError("outside_window", f"The reporting window for this problem is {window} days after delivery and this order was delivered {days} days ago. Offer handoff_to_human for a review.",
                        days_since_delivery=days, window_days=window)
    if not a.get("has_photo"):
        raise ToolError("photo_required", "A photo of the item and the box is required. Ask the customer to confirm they have one; they will email it to care@nadanpantry.example quoting the order number.")
    lines = {r["sku"]: r for r in db.rows(ctx.con, "select oi.sku, p.name, oi.qty, oi.price from order_items oi join products p on p.sku = oi.sku where oi.order_id = ?", (order["id"],))}
    skus = [s.upper() for s in a.get("item_skus", [])]
    if not skus:
        raise ToolError("missing_argument", "Which items are affected? Ask the customer, then pass their sku codes in item_skus.", order_items=list(lines.values()))
    bad = [s for s in skus if s not in lines]
    if bad:
        raise ToolError("bad_argument", f"These items are not in the order: {bad}.", order_items=list(lines.values()))
    if db.one(ctx.con, "select id from approvals where order_id = ? and kind = 'refund' and status = 'pending'", (order["id"],)):
        raise ToolError("duplicate", "A refund request for this order is already waiting for the team.")
    amount = sum(lines[s]["price"] * lines[s]["qty"] for s in skus)          # computed here, never taken from the model
    cur = ctx.con.execute(
        "insert into approvals(session_id, order_id, kind, amount, reason, evidence, needs_owner, created_at) values (?,?,?,?,?,?,?,?)",
        (ctx.session_id, order["id"], "refund", amount, f"{reason}: {a.get('description', '')}".strip(), "customer says a photo is available",
         1 if amount > OWNER_LIMIT else 0, db.now_iso()))
    return {"approval_id": cur.lastrowid, "status": "pending", "amount_rs": amount,
            "message": "Request sent to the team. It is NOT approved yet. Tell the customer the team reviews requests on working days and refunds, if approved, take 5 to 7 working days."}


def request_cancellation(ctx: Ctx, a: dict) -> dict:
    order = _require_access(ctx, a["order_id"])
    if order["status"] not in ("placed", "packing"):
        raise ToolError("not_cancellable", f"This order is {order['status']}. Only orders that are Placed or Packing can be cancelled.")
    if not a.get("confirmed"):
        return {"needs_confirmation": True, "message": "Ask the customer to confirm the cancellation clearly, then call again with confirmed=true."}
    ctx.con.execute("update orders set status = 'cancelled' where id = ?", (order["id"],))
    return {"order_id": order["id"], "status": "cancelled", "message": "Cancelled. The full amount is refunded to the original payment method within 5 to 7 working days (cash on delivery orders had no payment)."}


def handoff_to_human(ctx: Ctx, a: dict) -> dict:
    cur = ctx.con.execute("insert into handoffs(session_id, reason, summary, created_at) values (?,?,?,?)",
                          (ctx.session_id, a["reason"], a["summary"], db.now_iso()))
    return {"handoff_id": cur.lastrowid, "message": "The team has your case. They reply on working days between 9 am and 6 pm, by email or phone."}


# ----- staff-only tools ------------------------------------------------------------------------------

def sales_summary(ctx: Ctx, a: dict) -> dict:
    days = max(1, min(int(a.get("days", 7)), 90))
    since = (ctx.today - timedelta(days=days - 1)).isoformat()
    base = db.one(ctx.con, "select count(*) n, coalesce(sum(total),0) revenue from orders where created_at >= ? and status <> 'cancelled'", (since,))
    top = db.rows(ctx.con, """select p.name, sum(oi.qty) qty from order_items oi join orders o on o.id = oi.order_id join products p on p.sku = oi.sku
                              where o.created_at >= ? and o.status <> 'cancelled' group by p.name order by qty desc limit 5""", (since,))
    status = {r["status"]: r["n"] for r in db.rows(ctx.con, "select status, count(*) n from orders where created_at >= ? group by status", (since,))}
    return {"days": days, "orders": base["n"], "revenue_rs": base["revenue"], "average_order_rs": round(base["revenue"] / base["n"]) if base["n"] else 0,
            "top_products": top, "orders_by_status": status}


def low_stock(ctx: Ctx, a: dict) -> dict:
    t = int(a.get("threshold", 10))
    return {"threshold": t, "items": db.rows(ctx.con, "select p.name, s.qty, s.restock_date from stock s join products p on p.sku = s.sku where s.qty <= ? order by s.qty", (t,))}


def pending_approvals(ctx: Ctx, a: dict) -> dict:
    return {"approvals": db.rows(ctx.con, "select id, order_id, kind, amount, reason, needs_owner, created_at from approvals where status = 'pending' order by id"),
            "note": "Only a human can approve or reject these, in the staff console."}


def late_shipments(ctx: Ctx, a: dict) -> dict:
    rows = db.rows(ctx.con, """select s.order_id, s.carrier, s.tracking_no, s.eta, o.city from shipments s join orders o on o.id = s.order_id
                               where o.status = 'shipped' and s.eta < ? order by s.eta""", (ctx.today.isoformat(),))
    for r in rows:
        r["days_late"] = (ctx.today - date.fromisoformat(r["eta"])).days
    return {"late": rows, "playbook_hint": "Delays over 10 working days past the estimate qualify for free shipping on the next order (search the playbook for details)."}


TOOLS: list[Tool] = [
    Tool("search_knowledge", "Search the shop's documents (shipping, returns, cancellations, storage, allergens, products, FAQ). Use a short, specific query in your own words. Results carry a source_id to cite.",
         _obj({"query": {"type": "string", "description": "What to look up"}, "top_k": {"type": "integer", "description": "How many passages, 1 to 6"}}, ["query"]), search_knowledge),
    Tool("lookup_order", "Look up an order's status, items and shipment. Customers must give the order number AND the email or phone used for the order.",
         _obj({"order_id": {"type": "string", "description": "Like NP-10231"}, "contact": {"type": "string", "description": "Email or phone number on the order (not needed for staff)"}}, ["order_id"]), lookup_order),
    Tool("check_stock", "Check whether a product is in stock.", _obj({"product": {"type": "string"}}, ["product"]), check_stock),
    Tool("request_refund", "Send a refund request to the team for a delivered order. This does NOT refund anything; a person decides. Requires a verified order, an open reporting window and a photo.",
         _obj({"order_id": {"type": "string"}, "item_skus": {"type": "array", "items": {"type": "string"}, "description": "sku codes of the affected items from the order"},
               "reason_type": {"type": "string", "enum": ["damaged", "wrong_item", "missing_item", "spoiled"]},
               "description": {"type": "string", "description": "What the customer reported, in one or two sentences"},
               "has_photo": {"type": "boolean", "description": "True only if the customer says they have a photo to send"}}, ["order_id", "reason_type", "description"]),
         request_refund, writes=True),
    Tool("request_cancellation", "Cancel an order that is Placed or Packing. First call with confirmed=false, ask the customer to confirm, then call with confirmed=true.",
         _obj({"order_id": {"type": "string"}, "confirmed": {"type": "boolean"}}, ["order_id"]), request_cancellation, writes=True),
    Tool("handoff_to_human", "Pass the case to the support team when you cannot help, the customer asks for a person, or something is outside the policy.",
         _obj({"reason": {"type": "string"}, "summary": {"type": "string", "description": "Everything the team needs so the customer does not repeat themselves"}}, ["reason", "summary"]),
         handoff_to_human, writes=True),
    Tool("sales_summary", "Orders, revenue, top products and order statuses for the last N days.", _obj({"days": {"type": "integer"}}), sales_summary, roles=("staff",)),
    Tool("low_stock", "Products at or below a stock threshold.", _obj({"threshold": {"type": "integer"}}), low_stock, roles=("staff",)),
    Tool("pending_approvals", "Refund requests waiting for a human decision.", _obj({}), pending_approvals, roles=("staff",)),
    Tool("late_shipments", "Shipped orders past their estimated delivery date.", _obj({}), late_shipments, roles=("staff",)),
]
BY_NAME = {t.name: t for t in TOOLS}


def specs_for(role: str) -> list[dict]:
    return [t.api_spec() for t in TOOLS if role in t.roles]


def run_tool(ctx: Ctx, name: str, args: dict) -> tuple[dict, bool, int]:
    """Run one tool call. Returns (result, ok, milliseconds). Errors come back as data the model can read."""
    start = time.perf_counter()
    tool = BY_NAME.get(name)
    try:
        if tool is None or ctx.role not in tool.roles:
            raise ToolError("unknown_tool", f"There is no tool called {name}.")      # the same answer for 'does not exist' and 'not allowed'
        result, ok = tool.fn(ctx, validate(tool.schema, args)), True
    except ToolError as e:
        result, ok = {"error": e.code, "message": e.message, **e.extra}, False
    except Exception as e:  # a bug in a tool must not crash the conversation
        result, ok = {"error": "tool_failed", "message": "That tool failed. Do not retry more than once; offer handoff_to_human."}, False
        ctx.events.append({"name": "tool_exception", "tool": name, "detail": repr(e)})
    return result, ok, int((time.perf_counter() - start) * 1000)
