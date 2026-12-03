"""A stand-in for a language model, so the whole app runs without an API key.

It is NOT a language model. It picks a tool with keyword rules and writes answers from templates, so it only handles the
example questions in the README. Everything else in the system (tools, retrieval, approvals, traces) is real and is the
same code that runs with Claude. Set ANTHROPIC_API_KEY to switch to the real model.
"""
from __future__ import annotations

import json
import re

from ..rag.text import content_terms, stem
from .llm import LLMResponse

ORDER_ID = re.compile(r"\bNP-\d{5}\b", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<!\d)[6-9]\d{9}(?!\d)")
YES = re.compile(r"\b(yes|yep|confirm|go ahead|please do|sure)\b", re.I)


def _text_of(m: dict) -> str:
    c = m["content"]
    return c if isinstance(c, str) else " ".join(b.get("text", "") for b in c if b.get("type") == "text")


def _tool_results(m: dict, prev: dict | None) -> list[tuple[str, dict]]:
    names = {b["id"]: b["name"] for b in (prev["content"] if prev else []) if b.get("type") == "tool_use"}
    out = []
    for b in m["content"]:
        if b.get("type") == "tool_result":
            out.append((names.get(b["tool_use_id"], "?"), json.loads(b["content"])))
    return out


def _verified_order(messages: list[dict]) -> dict | None:
    found = None
    for i, m in enumerate(messages):
        if m["role"] == "user" and isinstance(m["content"], list) and any(b.get("type") == "tool_result" for b in m["content"]):
            for name, res in _tool_results(m, messages[i - 1] if i else None):
                if name == "lookup_order" and "order_id" in res:
                    found = res
    return found


def _use(name: str, **inp) -> LLMResponse:
    return LLMResponse([{"type": "tool_use", "id": f"demo_{abs(hash(name + json.dumps(inp, sort_keys=True))) % 10**8}", "name": name, "input": inp}], "tool_use")


def _say(t: str) -> LLMResponse:
    return LLMResponse([{"type": "text", "text": t}])


def _best_sentences(text: str, query: str, n: int = 2) -> str:
    q = {stem(t) for t in content_terms(query)}
    parts = [p.strip("- ").strip() for p in re.split(r"(?<=[.!?])\s+|\n", text) if p.strip()]
    scored = sorted(range(len(parts)), key=lambda i: (-len({stem(t) for t in content_terms(parts[i])} & q), i))
    keep = sorted(scored[:n])
    return " ".join(parts[i] if parts[i].endswith((".", "!", "?")) else parts[i] + "." for i in keep)


class DemoLLM:
    name = "demo (scripted rules, not a language model)"

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        staff = "STAFF MODE" in system
        last = messages[-1]
        if last["role"] == "user" and isinstance(last["content"], list) and any(b.get("type") == "tool_result" for b in last["content"]):
            return self._after_tools(messages, staff)
        return self._on_user(messages, _text_of(last), staff)

    # ----- choosing a tool --------------------------------------------------------------------------
    def _on_user(self, messages, text: str, staff: bool) -> LLMResponse:
        low = text.lower()
        oid = (ORDER_ID.search(text) or [None])[0]
        contact = (EMAIL.search(text) or PHONE.search(text) or [None])[0]
        verified = _verified_order(messages)
        if staff:
            if oid:
                return _use("lookup_order", order_id=oid.upper())
            if re.search(r"sales|revenue|how many orders", low):
                days = re.search(r"(\d+)\s*day", low)
                return _use("sales_summary", days=int(days.group(1)) if days else 7)
            if "stock" in low:
                return _use("low_stock", threshold=10)
            if re.search(r"approval|pending|refund request", low) and not re.search(r"limit|policy|playbook", low):
                return _use("pending_approvals")
            if re.search(r"late|delay", low):
                return _use("late_shipments")
            return _use("search_knowledge", query=text)
        if oid and contact:
            return _use("lookup_order", order_id=oid.upper(), contact=contact)
        if YES.search(low) and self._asked(messages, "pass your question"):
            earlier = [_text_of(m) for m in messages[:-1] if m["role"] == "user" and _text_of(m)]
            return _use("handoff_to_human", reason="question not covered by the documents", summary=f"Customer asked: {(earlier[-1] if earlier else '')[:300]}")
        if re.search(r"\bcancel", low) or (YES.search(low) and self._asked(messages, "cancel")):
            if not verified:
                return _say("I can help with that. Please send your order number and the email or phone number used for the order.")
            if verified["status"] not in ("placed", "packing"):
                return _use("request_cancellation", order_id=verified["order_id"])
            if YES.search(low) and self._asked(messages, "cancel"):
                return _use("request_cancellation", order_id=verified["order_id"], confirmed=True)
            return _say(f"Order {verified['order_id']} is {verified['status']}, so it can still be cancelled. Do you confirm you want to cancel it? Please reply yes to confirm.")
        reason = next((r for k, r in (("damag", "damaged"), ("broken", "damaged"), ("leak", "damaged"), ("crush", "damaged"), ("wrong", "wrong_item"), ("missing", "missing_item"),
                                      ("spoil", "spoiled"), ("mould", "spoiled"), ("stale", "spoiled")) if k in low), None)
        if reason or (YES.search(low) and self._asked(messages, "photo")):
            if not verified:
                return _say("Sorry about that. Please send your order number and the email or phone number used for the order so I can check it.")
            if "photo" not in low and not YES.search(low):
                return _say("I am sorry the order arrived like this. Do you have a photo of the item and the box? The team needs it to review a refund. Reply yes if you do.")
            names = [i for i in verified["items"] if i["name"].lower().split()[0] in low] or verified["items"][:1]
            return _use("request_refund", order_id=verified["order_id"], item_skus=[i["sku"] for i in names], reason_type=reason or "damaged",
                        description=text[:200], has_photo=True)
        if oid:
            return _say("Thanks. To protect your privacy I also need the email or phone number used for that order.")
        if re.search(r"where is my|track|my order|order status", low):
            return _say("Sure. Please send your order number (like NP-10231) and the email or phone number used for the order.")
        if re.search(r"in stock|available|do you have|stock", low) and not re.search(r"deliver|ship", low):
            return _use("check_stock", product=text)
        if re.fullmatch(r"\W*(hi|hello|hey|namaste)\W*", low):
            return _say("Hello! I can answer questions about shipping, returns, products and ingredients, and help with your order. What do you need?")
        return _use("search_knowledge", query=text)

    @staticmethod
    def _asked(messages, word: str) -> bool:
        for m in reversed(messages[:-1]):
            if m["role"] == "assistant":
                return word in _text_of(m).lower()
        return False

    # ----- writing the answer -----------------------------------------------------------------------
    def _after_tools(self, messages, staff: bool) -> LLMResponse:
        name, res = _tool_results(messages[-1], messages[-2])[-1]
        user_q = next((_text_of(m) for m in reversed(messages[:-1]) if m["role"] == "user" and _text_of(m)), "")
        if "error" in res:
            msgs = {"not_found": "I could not find an order with that number and contact. Please check both and try again.",
                    "photo_required": "The team needs a photo of the item and the box to review this. Please email it to care@nadanpantry.example with your order number, then tell me and I will send the request.",
                    "outside_window": "That order was delivered too long ago for me to send a refund request. I will pass this to the team to review.",
                    "duplicate": "A refund request for this order is already with the team.",
                    "not_cancellable": f"Sorry, {res.get('message', '')}"}
            if res["error"] == "outside_window":
                return _use("handoff_to_human", reason="refund outside reporting window", summary=f"Customer reported a problem outside the window. {res['message']}")
            return _say(msgs.get(res["error"], res.get("message", "Sorry, I could not do that.")))
        if name == "search_knowledge":
            if res["confidence"] == "low" or not res["results"]:
                return _say("I do not have that information in our policies, so I would rather not guess. Would you like me to pass your question to the team?")
            top = res["results"][0]
            extra = f" (This is from the notice dated {top['updated']}.)" if "festival" in top["source_id"] else ""
            return _say(f"{_best_sentences(top['text'], user_q)} [{top['source_id']}]{extra}")
        if name == "lookup_order":
            lines = ", ".join(f"{i['qty']} x {i['name']}" for i in res["items"])
            out = f"Order {res['order_id']} is {res['status']}. Items: {lines}. Total Rs {res['total_rs']}."
            ship = res.get("shipment")
            if ship and res["status"] == "shipped":
                out += f" It is with {ship['carrier']} (tracking {ship['tracking_no']}), expected by {ship['eta']}." + (" It is running late." if ship["late"] else "")
            if res.get("delivered_on"):
                out += f" Delivered on {res['delivered_on']}."
            if res["cancellable"]:
                out += " It can still be cancelled."
            return _say(out)
        if name == "check_stock":
            return _say(" ".join(f"{p['name']} ({p['unit']}, Rs {p['price_rs']}): {p['availability']}." + (f" Expected back on {p['restock_date']}." if p["restock_date"] else "") for p in res["products"]))
        if name == "request_refund":
            return _say(f"I have sent refund request #{res['approval_id']} for Rs {res['amount_rs']} to the team. It is not approved yet. They review on working days, and if approved the money reaches you in 5 to 7 working days.")
        if name == "request_cancellation":
            return _say("Done, the order is cancelled. The amount is refunded to the original payment method within 5 to 7 working days." if res.get("status") == "cancelled"
                        else "Please confirm that you want to cancel the order.")
        if name == "handoff_to_human":
            return _say(f"I have passed this to the team (case #{res['handoff_id']}). They reply on working days between 9 am and 6 pm.")
        if name == "sales_summary":
            tops = ", ".join(f"{p['name']} ({p['qty']})" for p in res["top_products"][:3])
            return _say(f"Last {res['days']} days: {res['orders']} orders, Rs {res['revenue_rs']} revenue, average Rs {res['average_order_rs']}. Top sellers: {tops}.")
        if name == "low_stock":
            return _say("Low stock: " + ", ".join(f"{i['name']} ({i['qty']}{', back ' + i['restock_date'] if i['restock_date'] else ''})" for i in res["items"]) + ".")
        if name == "pending_approvals":
            n = len(res["approvals"])
            return _say(f"{n} refund request{'s' if n != 1 else ''} waiting: " + "; ".join(f"#{a['id']} {a['order_id']} Rs {a['amount']}{' (owner)' if a['needs_owner'] else ''}" for a in res["approvals"]) + ". Decide in the Approvals tab." if n else "No refund requests are waiting.")
        if name == "late_shipments":
            return _say(("Late shipments: " + "; ".join(f"{r['order_id']} {r['days_late']} days past {r['eta']} ({r['carrier']})" for r in res["late"]) + ".") if res["late"] else "No shipments are late.")
        return _say("Done.")
