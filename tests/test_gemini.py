import json

from sahayi.agent.llm import GeminiLLM
from conftest import final_of, run


def openai_reply(content=None, tool_calls=None):
    return {"choices": [{"message": {"role": "assistant", "content": content, "tool_calls": tool_calls}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


def test_tools_are_translated_to_openai_functions():
    spec = {"name": "lookup_order", "description": "Find an order", "input_schema": {"type": "object", "properties": {"order_id": {"type": "string"}}}}
    out = GeminiLLM.to_openai_tools([spec])
    assert out == [{"type": "function", "function": {"name": "lookup_order", "description": "Find an order", "parameters": spec["input_schema"]}}]


def test_messages_round_trip_including_tool_calls_and_signatures():
    llm = GeminiLLM("k", "m")
    resp = llm.from_openai(openai_reply(tool_calls=[{"id": "c1", "type": "function", "extra_content": {"google": {"thought_signature": "sig"}},
                                                     "function": {"name": "search_knowledge", "arguments": '{"query": "refunds"}'}}]))
    assert resp.stop_reason == "tool_use"
    assert resp.tool_uses == [{"type": "tool_use", "id": "c1", "name": "search_knowledge", "input": {"query": "refunds"}}]
    assert resp.usage == {"input_tokens": 10, "output_tokens": 5}

    msgs = llm.to_openai_messages("sys", [
        {"role": "user", "content": [{"type": "text", "text": "how long do refunds take?"}]},
        {"role": "assistant", "content": resp.content},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": '{"results": []}'}]},
    ])
    assert msgs[0] == {"role": "system", "content": "sys"}
    assert msgs[1] == {"role": "user", "content": "how long do refunds take?"}
    call = msgs[2]["tool_calls"][0]
    assert call["id"] == "c1" and json.loads(call["function"]["arguments"]) == {"query": "refunds"}
    assert call["extra_content"] == {"google": {"thought_signature": "sig"}}     # signature is sent back
    assert msgs[3] == {"role": "tool", "tool_call_id": "c1", "content": '{"results": []}'}


def test_missing_tool_call_id_and_bad_arguments_are_handled():
    resp = GeminiLLM("k", "m").from_openai(openai_reply(tool_calls=[{"function": {"name": "check_stock", "arguments": "not json"}}]))
    use = resp.tool_uses[0]
    assert use["id"].startswith("call_") and use["input"] == {}


def test_agent_runs_a_full_turn_with_gemini(make_agent, monkeypatch):
    replies = [openai_reply(tool_calls=[{"id": "c1", "type": "function", "function": {"name": "search_knowledge", "arguments": '{"query": "refund time"}'}}]),
               openai_reply(content="Refunds take 5 to 7 working days.")]
    sent = []

    class FakeResponse:
        status_code, headers = 200, {}

        def __init__(self, data):
            self.data = data

        def json(self):
            return self.data

    def fake_post(url, json=None, headers=None, timeout=None):
        sent.append(json)
        return FakeResponse(replies.pop(0))

    import requests
    monkeypatch.setattr(requests, "post", fake_post)
    agent, sid = make_agent(GeminiLLM("k", "gemini-test"))
    events = run(agent, sid, "how long do refunds take?")
    assert [e["type"] for e in events] == ["tool_call", "tool_result", "final"]
    assert final_of(events)["text"] == "Refunds take 5 to 7 working days."
    assert sent[1]["messages"][-1]["role"] == "tool"          # the search result went back to the model
