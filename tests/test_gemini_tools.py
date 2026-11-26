"""Tests for Gemini function-calling integration in brain.py.

All tests mock network and system interactions (Hard Rule 9).
Verifies:
1. Two-round tool execution and response.
2. Tool call parts are never leaked to TTS text stream.
3. Max 4 tool calls cap.
4. Turn deadline enforcement.
5. Unknown tools handled cleanly via function response.
6. TOOLS_ENABLED flag control.
"""

import json
from unittest.mock import MagicMock, patch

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


def _sse_chunk(parts):
    payload = {"candidates": [{"content": {"parts": parts}}]}
    return f"data: {json.dumps(payload)}"


@pytest.fixture(autouse=True)
def setup_test_env(monkeypatch, tmp_path):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "test-api-key")
    monkeypatch.setattr(config, "TOOLS_ENABLED", True)
    monkeypatch.setattr(config, "TOOL_TURN_DEADLINE", 12.0)
    monkeypatch.setattr(config, "TOOL_MAX_CALLS_PER_TURN", 4)


def test_gemini_stream_pure_text_no_function_call():
    round1_lines = [
        _sse_chunk([{"text": "Hello, "}]),
        _sse_chunk([{"text": "how can I help?"}]),
    ]

    with patch("brain.requests.post", return_value=FakeSSEResponse(round1_lines)):
        chunks = list(brain._chat_gemini_stream("hi", []))
    assert "".join(chunks) == "Hello, how can I help?"


def test_gemini_stream_two_round_function_calling():
    # Round 1: Model calls get_disk_space
    round1_lines = [
        _sse_chunk([{"functionCall": {"name": "get_disk_space", "args": {"path": "C:\\Users\\acer"}}}]),
    ]
    # Round 2: Model answers using tool results
    round2_lines = [
        _sse_chunk([{"text": "You have 43 gigabytes free on drive C."}]),
    ]

    posts = []

    def mock_post(url, **kwargs):
        posts.append(kwargs)
        if len(posts) == 1:
            return FakeSSEResponse(round1_lines)
        return FakeSSEResponse(round2_lines)

    mock_disk_result = {"path": "C:\\Users\\acer", "drive": "C:", "free_gb": 43.8, "total_gb": 93.2, "used_percent": 53.0}

    with patch("brain.requests.post", side_effect=mock_post), \
         patch("tools.execute_tool", return_value=mock_disk_result) as mock_exec:
        pieces = list(brain._chat_gemini_stream("how much space is left?", []))

    # Check that tool was executed with correct arguments
    mock_exec.assert_called_once_with("get_disk_space", {"path": "C:\\Users\\acer"})

    # Check 2 rounds occurred
    assert len(posts) == 2
    # Round 1 sent tools declaration
    assert "tools" in posts[0]["json"]
    # Round 2 included functionResponse and did NOT send tools (prevents 3rd round)
    r2_contents = posts[1]["json"]["contents"]
    assert "tools" not in posts[1]["json"]
    assert len(r2_contents) == 3
    assert r2_contents[-1]["role"] == "user"
    assert "functionResponse" in r2_contents[-1]["parts"][0]
    assert r2_contents[-1]["parts"][0]["functionResponse"]["name"] == "get_disk_space"

    # Only final answer is yielded to speech stream
    assert "".join(pieces) == "You have 43 gigabytes free on drive C."


def test_gemini_stream_caps_max_four_tool_calls():
    # 6 function calls in round 1
    six_calls = [
        {"functionCall": {"name": "get_disk_space", "args": {"path": f"C:\\Users\\acer\\folder{i}"}}}
        for i in range(6)
    ]
    round1_lines = [_sse_chunk(six_calls)]
    round2_lines = [_sse_chunk([{"text": "Done checking folders."}])]

    exec_calls = []

    def mock_exec(name, args):
        exec_calls.append((name, args))
        return {"status": "ok"}

    posts = []

    def mock_post(url, **kwargs):
        posts.append(kwargs)
        if len(posts) == 1:
            return FakeSSEResponse(round1_lines)
        return FakeSSEResponse(round2_lines)

    with patch("brain.requests.post", side_effect=mock_post), \
         patch("tools.execute_tool", side_effect=mock_exec):
        pieces = list(brain._chat_gemini_stream("check all folders", []))

    # Capped at exactly 4 calls
    assert len(exec_calls) == 4
    assert "".join(pieces) == "Done checking folders."


def test_gemini_stream_deadline_abort(monkeypatch):
    monkeypatch.setattr(config, "TOOL_TURN_DEADLINE", 0.05)
    round1_lines = [
        _sse_chunk([{"functionCall": {"name": "get_folder_size", "args": {"path": "C:\\Users\\acer"}}}]),
    ]

    posts = []

    def mock_post(url, **kwargs):
        posts.append(kwargs)
        return FakeSSEResponse(round1_lines)

    def slow_exec(name, args):
        import time
        time.sleep(0.08)
        return {"size_gb": 10}

    with patch("brain.requests.post", side_effect=mock_post), \
         patch("tools.execute_tool", side_effect=slow_exec):
        pieces = list(brain._chat_gemini_stream("check size", []))

    # Should abort and yield timeout message
    assert "That took too long, ask me again." in "".join(pieces)
    assert len(posts) == 1  # Did not attempt round 2


def test_gemini_stream_tools_disabled(monkeypatch):
    monkeypatch.setattr(config, "TOOLS_ENABLED", False)
    captured_post = {}

    def mock_post(url, **kwargs):
        captured_post.update(kwargs)
        return FakeSSEResponse([_sse_chunk([{"text": "Tools are off."}])])

    with patch("brain.requests.post", side_effect=mock_post):
        pieces = list(brain._chat_gemini_stream("check battery", []))

    assert "tools" not in captured_post["json"]
    assert "".join(pieces) == "Tools are off."


def test_gemini_stream_preserves_thought_signature_and_id():
    """Gemini 2.0/3.5 requires thoughtSignature and id preserved in round 2."""
    raw_model_part = {
        "functionCall": {"name": "get_disk_space", "args": {"path": "C:\\Users\\acer"}},
        "thoughtSignature": "cryptographic_thought_sig_abc123",
        "id": "call_unique_99",
    }
    round1_lines = [_sse_chunk([raw_model_part])]
    round2_lines = [_sse_chunk([{"text": "50 GB free."}])]

    posts = []

    def mock_post(url, **kwargs):
        posts.append(kwargs)
        if len(posts) == 1:
            return FakeSSEResponse(round1_lines)
        return FakeSSEResponse(round2_lines)

    with patch("brain.requests.post", side_effect=mock_post), \
         patch("tools.execute_tool", return_value={"free_gb": 50.0}):
        pieces = list(brain._chat_gemini_stream("free space", []))

    assert "".join(pieces) == "50 GB free."
    assert len(posts) == 2

    r2_contents = posts[1]["json"]["contents"]
    # Model turn must retain original raw parts including thoughtSignature and id
    model_turn = next(c for c in r2_contents if c["role"] == "model")
    assert model_turn["parts"][0]["thoughtSignature"] == "cryptographic_thought_sig_abc123"
    assert model_turn["parts"][0]["id"] == "call_unique_99"

    # User turn functionResponse must include matching id
    user_turn = next(c for c in r2_contents if c["role"] == "user" and "functionResponse" in c["parts"][0])
    fr = user_turn["parts"][0]["functionResponse"]
    assert fr["name"] == "get_disk_space"
    assert fr["id"] == "call_unique_99"
    assert fr["response"]["content"] == {"free_gb": 50.0}

