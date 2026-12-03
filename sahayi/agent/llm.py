"""Talking to a model. The agent only needs one method, complete(), so any model can sit behind it.

AnthropicLLM calls the Claude Messages API over plain HTTPS (no SDK needed, so you can see exactly what is sent).
ScriptedLLM replays prepared responses, for tests. DemoLLM (demo.py) fakes a model with rules so the app runs without a key.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class LLMResponse:
    content: list[dict]                 # blocks: {"type": "text", "text": ...} or {"type": "tool_use", "id", "name", "input"}
    stop_reason: str = "end_turn"
    usage: dict = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "".join(b["text"] for b in self.content if b.get("type") == "text").strip()

    @property
    def tool_uses(self) -> list[dict]:
        return [b for b in self.content if b.get("type") == "tool_use"]


class LLMError(Exception):
    pass


def clean_blocks(blocks: list[dict]) -> list[dict]:
    """Keep only the fields the API accepts back, so stored replies can be replayed safely."""
    keep = {"text": ("type", "text"), "tool_use": ("type", "id", "name", "input"), "tool_result": ("type", "tool_use_id", "content", "is_error")}
    return [{k: b[k] for k in keep.get(b.get("type"), ()) if k in b} for b in blocks if b.get("type") in keep]


class AnthropicLLM:
    name = "claude"
    URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key: str, model: str, max_tokens: int = 1024, timeout: int = 60, retries: int = 3):
        self.api_key, self.model, self.max_tokens, self.timeout, self.retries = api_key, model, max_tokens, timeout, retries
        self.name = model

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        import requests

        # cache_control marks the unchanging start of the prompt (tools + system) so repeated calls are cheaper and faster.
        tool_specs = [dict(t) for t in tools]
        if tool_specs:
            tool_specs[-1]["cache_control"] = {"type": "ephemeral"}
        body = {"model": self.model, "max_tokens": self.max_tokens, "temperature": 0.2,
                "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                "messages": messages, "tools": tool_specs}
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        for attempt in range(self.retries + 1):
            try:
                r = requests.post(self.URL, json=body, headers=headers, timeout=self.timeout)
            except requests.RequestException as e:
                if attempt == self.retries:
                    raise LLMError(f"Could not reach the model: {e}") from e
                time.sleep(2 ** attempt)
                continue
            if r.status_code in (429, 500, 502, 503, 529) and attempt < self.retries:
                time.sleep(float(r.headers.get("retry-after", 2 ** attempt)))
                continue
            if r.status_code != 200:
                raise LLMError(f"Model API error {r.status_code}: {r.text[:300]}")
            data = r.json()
            return LLMResponse(content=clean_blocks(data.get("content", [])), stop_reason=data.get("stop_reason", "end_turn"), usage=data.get("usage", {}))
        raise LLMError("Model API did not answer.")


class GeminiLLM:
    """Google Gemini through its OpenAI-compatible endpoint.

    The rest of the app speaks the Claude message format (text / tool_use / tool_result blocks),
    so this class translates on the way out and back. Nothing else needs to know which model is used.
    """
    URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"

    def __init__(self, api_key: str, model: str, max_tokens: int = 1024, timeout: int = 60, retries: int = 3):
        self.api_key, self.model, self.max_tokens, self.timeout, self.retries = api_key, model, max_tokens, timeout, retries
        self.name = model
        # Gemini 3 returns a "thought signature" with each tool call and wants it sent back with that call.
        # The app's stored blocks keep only standard fields, so remember them here by tool call id.
        self._extra: dict[str, dict] = {}

    @staticmethod
    def to_openai_tools(tools: list[dict]) -> list[dict]:
        return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                  "parameters": t.get("input_schema", {"type": "object", "properties": {}})}}
                for t in tools]

    def to_openai_messages(self, system: str, messages: list[dict]) -> list[dict]:
        import json

        out = [{"role": "system", "content": system}]
        for m in messages:
            blocks = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
            if m["role"] == "assistant":
                text_part = "".join(b["text"] for b in blocks if b.get("type") == "text")
                calls = []
                for b in blocks:
                    if b.get("type") == "tool_use":
                        c = {"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b.get("input", {}))}}
                        if b["id"] in self._extra:
                            c["extra_content"] = self._extra[b["id"]]
                        calls.append(c)
                msg = {"role": "assistant", "content": text_part or None}
                if calls:
                    msg["tool_calls"] = calls
                out.append(msg)
            else:
                # tool results become "tool" messages; plain text stays a user message
                for b in blocks:
                    if b.get("type") == "tool_result":
                        content = b.get("content", "")
                        out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                                    "content": content if isinstance(content, str) else json.dumps(content)})
                texts = "".join(b["text"] for b in blocks if b.get("type") == "text")
                if texts:
                    out.append({"role": "user", "content": texts})
        return out

    def from_openai(self, data: dict) -> LLMResponse:
        import json
        import uuid

        msg = (data.get("choices") or [{}])[0].get("message") or {}
        content: list[dict] = []
        if msg.get("content"):
            content.append({"type": "text", "text": msg["content"]})
        for c in msg.get("tool_calls") or []:
            fn = c.get("function", {})
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            tid = c.get("id") or f"call_{uuid.uuid4().hex[:12]}"
            if c.get("extra_content"):
                self._extra[tid] = c["extra_content"]
            content.append({"type": "tool_use", "id": tid, "name": fn.get("name", ""), "input": args if isinstance(args, dict) else {}})
        u = data.get("usage") or {}
        return LLMResponse(content=content,
                           stop_reason="tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn",
                           usage={"input_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens")})

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        import requests

        body = {"model": self.model, "max_tokens": self.max_tokens, "temperature": 0.2,
                "messages": self.to_openai_messages(system, messages)}
        if tools:
            body["tools"] = self.to_openai_tools(tools)
        headers = {"Authorization": f"Bearer {self.api_key}", "content-type": "application/json"}
        for attempt in range(self.retries + 1):
            try:
                r = requests.post(self.URL, json=body, headers=headers, timeout=self.timeout)
            except requests.RequestException as e:
                if attempt == self.retries:
                    raise LLMError(f"Could not reach the model: {e}") from e
                time.sleep(2 ** attempt)
                continue
            if r.status_code in (429, 500, 502, 503) and attempt < self.retries:
                time.sleep(float(r.headers.get("retry-after", 2 ** attempt)))
                continue
            if r.status_code != 200:
                raise LLMError(f"Model API error {r.status_code}: {r.text[:300]}")
            return self.from_openai(r.json())
        raise LLMError("Model API did not answer.")


class ScriptedLLM:
    """Returns prepared responses in order, or calls a function with (system, messages, tools). For tests."""
    name = "scripted"

    def __init__(self, script):
        self.script, self.calls = script, []

    def complete(self, system, messages, tools) -> LLMResponse:
        self.calls.append({"system": system, "messages": messages, "tools": tools})
        item = self.script(system, messages, tools) if callable(self.script) else self.script.pop(0)
        return item if isinstance(item, LLMResponse) else LLMResponse(content=item[0] if isinstance(item, tuple) else item,
                                                                      stop_reason="tool_use" if any(b.get("type") == "tool_use" for b in (item[0] if isinstance(item, tuple) else item)) else "end_turn")


def text(t: str) -> list[dict]:
    return [{"type": "text", "text": t}]


def call(name: str, tool_id: str = "tu_1", **inp) -> list[dict]:
    return [{"type": "tool_use", "id": tool_id, "name": name, "input": inp}]
