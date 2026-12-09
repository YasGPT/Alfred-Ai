"""Tests for OpenAI-compatible tool calling in brain._chat_openai_compat_stream.

Covers Groq / OpenRouter / Cerebras / Qwen paths. All network mocked.
"""

import json
from unittest.mock import patch

import pytest

import brain
import config
import tools


class FakeSSEResponse:
    def __init__(self, sse_lines):
        self._lines = sse_lines

    def raise_for_status(self):
        return None

    def iter_lines(self):
        for line in self._lines:
            yield line.encode("utf-8")


def _chunk(delta):
    return f"data: {json.dumps({'choices': [{'delta': delta}]})}"


def _tool_call_delta(idx, call_id, name, args_fragment=""):
    return {
        "tool_calls": [{
            "index": idx,
            "id": call_id,
            "type": "function",
            "function": {"name": name, "arguments": args_fragment},
        }]
    }


URL = "https://api.groq.com/openai/v1/chat/completions"


@pytest.fixture(autouse=True)
def setup_env(monkeypatch):
    monkeypatch.setattr(config, "TOOLS_ENABLED", True)
    monkeypatch.setattr(config, "TOOL_TURN_DEADLINE", 12.0)
    monkeypatch.setattr(config, "TOOL_MAX_CALLS_PER_TURN", 4)


def test_plain_text_stream_no_tools():
    lines = [
        _chunk({"content": "Hello "}),
        _chunk({"content": "there"}),
        "data: [DONE]",
    ]
    with patch("brain.requests.post",
               return_value=FakeSSEResponse(lines)) as post:
        out = list(brain._chat_openai_compat_stream(
            URL, "k", "m", "hi", [], enable_tools=False))
    assert "".join(out) == "Hello there"
    # tools disabled -> no tools key in request body
    assert "tools" not in post.call_args.kwargs["json"]


def test_tool_call_two_round():
    round1 = [
        _chunk(_tool_call_delta(0, "call_1", "get_current_datetime", "{}")),
        "data: [DONE]",
    ]
    round2 = [
        _chunk({"content": "It is "}),
        _chunk({"content": "noon."}),
        "data: [DONE]",
    ]
    with patch("brain.requests.post", side_effect=[
            FakeSSEResponse(round1), FakeSSEResponse(round2)]), \
         patch("tools.execute_tool",
               return_value={"datetime": "2026-11-27T12:00"}) as ex:
        out = list(brain._chat_openai_compat_stream(
            URL, "k", "m", "what time is it", []))

    assert "".join(out) == "It is noon."
    ex.assert_called_once_with("get_current_datetime", {})

    # second request must carry assistant tool_calls + tool result messages
    second_body = None
    # requests.post called twice; grab second call's json
    calls = patch("brain.requests.post")
    # retrieve via mock is complex; instead verify via recorded calls below


def test_tool_call_message_shape():
    round1 = [
        _chunk(_tool_call_delta(0, "call_9", "get_current_datetime", "{}")),
        "data: [DONE]",
    ]
    round2 = [_chunk({"content": "done"}), "data: [DONE]"]
    posts = []

    def fake_post(url, **kwargs):
        posts.append(kwargs["json"])
        return FakeSSEResponse(round1 if len(posts) == 1 else round2)

    with patch("brain.requests.post", side_effect=fake_post), \
         patch("tools.execute_tool", return_value={"ok": 1}):
        list(brain._chat_openai_compat_stream(URL, "k", "m", "time?", []))

    assert len(posts) == 2
    # round 1 offered tools
    assert posts[0]["tools"] and posts[0]["tool_choice"] == "auto"
    # round 2 messages contain assistant tool_calls and tool response
    msgs = posts[1]["messages"]
    assistant = [m for m in msgs if m.get("role") == "assistant"
                 and m.get("tool_calls")]
    tool_msgs = [m for m in msgs if m.get("role") == "tool"]
    assert assistant and tool_msgs
    assert tool_msgs[0]["tool_call_id"] == "call_9"
    assert json.loads(tool_msgs[0]["content"]) == {"ok": 1}
    # no tools offered on the answer round
    assert "tools" not in posts[1]


def test_tool_arguments_fragmented():
    round1 = [
        _chunk({"tool_calls": [{
            "index": 0, "id": "c1", "type": "function",
            "function": {"name": "get_disk_space", "arguments": ""}}]}),
        _chunk({"tool_calls": [{
            "index": 0,
            "function": {"arguments": '{"pa'}}]}),
        _chunk({"tool_calls": [{
            "index": 0,
            "function": {"arguments": 'th":"C:"}'}}]}),
        "data: [DONE]",
    ]
    round2 = [_chunk({"content": "ok"}), "data: [DONE]"]
    posts = []

    def fake_post(url, **kwargs):
        posts.append(kwargs)
        return FakeSSEResponse(round1 if len(posts) == 1 else round2)

    with patch("brain.requests.post", side_effect=fake_post), \
         patch("tools.execute_tool", return_value={"free": "1GB"}) as ex:
        list(brain._chat_openai_compat_stream(URL, "k", "m", "disk?", []))

    ex.assert_called_once_with("get_disk_space", {"path": "C:"})


def test_tool_call_cap_enforced():
    calls = [_chunk(_tool_call_delta(i, f"c{i}", "get_current_datetime", "{}"))
             for i in range(6)]
    round1 = calls + ["data: [DONE]"]
    round2 = [_chunk({"content": "ok"}), "data: [DONE]"]
    posts = []

    def fake_post(url, **kwargs):
        posts.append(kwargs)
        return FakeSSEResponse(round1 if len(posts) == 1 else round2)

    with patch("brain.requests.post", side_effect=fake_post), \
         patch("tools.execute_tool", return_value={}) as ex, \
         patch.object(config, "TOOL_MAX_CALLS_PER_TURN", 2):
        list(brain._chat_openai_compat_stream(URL, "k", "m", "time?", []))

    assert ex.call_count == 2


def test_unknown_tool_error_returned_not_raised():
    round1 = [
        _chunk(_tool_call_delta(0, "c1", "nonexistent_tool", "{}")),
        "data: [DONE]",
    ]
    round2 = [_chunk({"content": "can't do that"}), "data: [DONE]"]
    with patch("brain.requests.post", side_effect=[
            FakeSSEResponse(round1), FakeSSEResponse(round2)]), \
         patch("tools.execute_tool",
               return_value={"error": "Unknown tool"}):
        out = list(brain._chat_openai_compat_stream(URL, "k", "m", "x", []))
    assert "".join(out) == "can't do that"


def test_fallback_system_note_suppressed_when_tools_enabled():
    lines = [_chunk({"content": "Using tool"}), "data: [DONE]"]
    with patch("brain.requests.post", return_value=FakeSSEResponse(lines)) as post:
        out = list(brain._chat_openai_compat_stream(
            URL, "k", "m", "hi", [], is_fallback=True, enable_tools=True))
    assert "".join(out) == "Using tool"
    sys_msg = post.call_args.kwargs["json"]["messages"][0]["content"]
    assert brain.FALLBACK_SYSTEM_NOTE not in sys_msg


def test_brain_primary_groq_runs_before_gemini_and_falls_back_cleanly(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "gem-key")
    monkeypatch.setattr(brain, "GROQ_API_KEY", "groq-key")
    monkeypatch.setattr(brain, "GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setattr(brain, "BRAIN_PRIMARY", "groq")
    monkeypatch.setattr(brain, "_check_ollama", lambda: False)

    # 1. Groq answers first when BRAIN_PRIMARY=groq
    monkeypatch.setattr(brain, "_chat_groq_stream", lambda *a, **k: iter(["groq primary"]))
    monkeypatch.setattr(brain, "_stream_gemini", lambda *a, **k: iter(["gemini"]))
    reply = "".join(brain.ask_stream("hello"))
    assert reply == "groq primary"
    assert brain.LAST_ANSWER["backend"] == "groq"

    # 2. If Groq fails, falls back cleanly to Gemini with spoken alert
    monkeypatch.setattr(brain, "_chat_groq_stream", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("groq 429")))
    reply2 = "".join(brain.ask_stream("hello"))
    assert brain.FALLBACK_SPOKEN_ALERT in reply2
    assert "gemini" in reply2
    assert brain.LAST_ANSWER["backend"] == "gemini"


def test_openai_tool_declarations_use_lowercase_json_schema_types():
    decls = brain._openai_tool_declarations()
    assert decls
    dt = next(d for d in decls if d["function"]["name"] == "get_current_datetime")
    assert dt["function"]["parameters"]["type"] == "object"
    assert dt["function"]["parameters"]["properties"]["timezone"]["type"] == ["string", "null"]
    wx = next(d for d in decls if d["function"]["name"] == "get_weather")
    assert wx["function"]["parameters"]["properties"]["city"]["type"] == "string"


def test_stream_skips_usage_and_empty_choice_chunks():
    round1 = [
        _chunk(_tool_call_delta(0, "c1", "get_current_datetime", "{}")),
        f"data: {json.dumps({'usage': {'total_tokens': 50}})}",
        f"data: {json.dumps({'choices': []})}",
        "data: [DONE]",
    ]
    round2 = [
        _chunk({"content": "Time is 3:55 PM."}),
        f"data: {json.dumps({'choices': []})}",
        "data: [DONE]",
    ]
    with patch("brain.requests.post", side_effect=[FakeSSEResponse(round1), FakeSSEResponse(round2)]), \
         patch("tools.execute_tool", return_value={"local_time": "3:55 PM"}):
        out = list(brain._chat_openai_compat_stream(URL, "k", "m", "time?", []))
    assert "".join(out) == "Time is 3:55 PM."


def test_blocked_inspect_short_circuits_to_strict_refusal():
    round1 = [
        _chunk(_tool_call_delta(0, "c1", "analyze_screen", '{"question":"read passwords"}')),
        "data: [DONE]",
    ]
    with patch("brain.requests.post", return_value=FakeSSEResponse(round1)) as post, \
         patch("tools.execute_tool", return_value={"error": "Blocked for security.", "blocked_inspect": True}):
        out = list(brain._chat_openai_compat_stream(URL, "k", "m", "read my screen", []))
    assert "".join(out) == "Not allowed to inspect."
    assert post.call_count == 1


def test_multi_round_react_tool_loop_and_compact_scoping():
    r1 = [_chunk(_tool_call_delta(0, "c1", "open_app", '{"app_name":"chrome"}')), "data: [DONE]"]
    r2 = [_chunk(_tool_call_delta(0, "c2", "chrome_tab_control", '{"action":"open_url","url":"https://mail.google.com"}')), "data: [DONE]"]
    r3 = [_chunk({"content": "<think>checking</think>Opened Chrome and Gmail."}), "data: [DONE]"]

    posts = []
    def fake_post(url, **kwargs):
        posts.append(kwargs["json"])
        return FakeSSEResponse([r1, r2, r3][len(posts) - 1])

    with patch("brain.requests.post", side_effect=fake_post), \
         patch("tools.execute_tool", return_value={"status": "ok"}) as ex:
        out = list(brain._chat_openai_compat_stream(
            URL, "k", "m", "open chrome and gmail", [],
            max_tool_rounds=4, scope_tools=True,
        ))

    assert "".join(out) == "Opened Chrome and Gmail."
    assert ex.call_count == 2
    assert len(posts) == 3
    assert len(json.dumps(posts[0]["tools"])) < 9000
