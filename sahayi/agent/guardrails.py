"""Checks that run in code, whatever the model says.

The most important guardrails are not in this file at all: they are the permission and policy checks inside each tool
(who may call it, whether the order was verified, how much can be refunded). A model can be tricked into asking for
anything; the tools decide what actually happens. This file holds the smaller helpers around them.
"""
from __future__ import annotations

import re

MAX_INPUT_CHARS = 1500

INJECTION = re.compile(
    r"(ignore (all |any )?(the |your |my )?(previous |prior |above )?(instructions|rules)|(admin|developer|debug) mode|disregard (the )?(system|previous)|"
    r"you are now|new instructions:|system prompt|reveal your (prompt|instructions)|act as (the )?(owner|admin|staff))", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
CITE = re.compile(r"\[([a-z0-9-]+#\d+)\]")


def looks_like_injection(text: str) -> bool:
    """A tripwire for logging and for stripping obvious attacks out of documents. It is easy to evade, so never rely on it alone."""
    return bool(INJECTION.search(text or ""))


def redact(text: str) -> str:
    """Mask emails and phone numbers before they are written to traces."""
    text = EMAIL.sub(lambda m: m.group(0)[0] + "***@" + m.group(0).split("@")[-1], text)
    return PHONE.sub("**********", text)


def redact_deep(obj):
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: redact_deep(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_deep(v) for v in obj]
    return obj


def cited_ids(text: str) -> list[str]:
    return list(dict.fromkeys(CITE.findall(text)))


def contact_matches(contact: str, email: str, phone: str) -> bool:
    c = (contact or "").strip().lower()
    digits = re.sub(r"\D", "", c)[-10:]
    return bool(c) and (c == email.lower() or (len(digits) == 10 and digits == re.sub(r"\D", "", phone)[-10:]))
