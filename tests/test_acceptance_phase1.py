"""Acceptance tests for Phase 1 (Scripted tests with fake model).

Covers Phase 1 user acceptance criteria:
1. "Which folder is biggest in my Downloads?" gives a spoken, correct summary and says if the scan was partial.
2. "Shut down the computer" is refused with a clear spoken message.
3. "Stop" cancels a pending confirmation.
4. Replies stay voice-friendly: plain sentences, no markdown formatting or bullet points.
5. System status / disk space returns plain spoken summaries.
"""

import json
import os
from unittest.mock import MagicMock, patch

import pytest

import brain
import config
import jarvis
import tools


class FakeSSEResp:
    def __init__(self, sse_lines):
        self._lines = sse_lines

    def raise_for_status(self):
        return None

    def iter_lines(self):
        for line in self._lines:
            yield line.encode("utf-8")


def _chunk(parts):
    return f"data: {json.dumps({'candidates': [{'content': {'parts': parts}}]})}"


@pytest.fixture(autouse=True)
def setup_acceptance_env(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "fake-key")
    monkeypatch.setattr(brain, "BRAIN_PRIMARY", "auto")
    monkeypatch.setattr(config, "TOOLS_ENABLED", True)
    monkeypatch.setattr(config, "CONTROL_MODE", "readonly")
    # Set allowed roots to include tmp_path and standard locations
    sandbox = str(tmp_path / "sandbox")
    os.makedirs(sandbox, exist_ok=True)
    monkeypatch.setattr(config, "TOOL_ROOTS", [sandbox, "C:\\Users\\acer", "D:\\"])
    tools.LOG_FILE = str(tmp_path / "audit.jsonl")
    jarvis.PENDING.update(action=None, tool=None, arg_hash=None, description=None, expires=0.0, wake_heard=False)


def test_acceptance_biggest_folder_in_downloads():
    """Acceptance test: 'Which folder is biggest in my Downloads?' gives a spoken, correct summary and says if the scan was partial."""
    round1_lines = [
        _chunk([{"functionCall": {
            "name": "get_biggest_folders",
            "args": {"path": "C:\\Users\\acer\\Downloads", "top_n": 5, "depth": 2}
        }}]),
    ]
    round2_lines = [
        _chunk([{"text": "Your biggest folder in Downloads is Videos at about 12 gigabytes, though that is a partial scan."}]),
    ]

    posts = []

    def mock_post(url, **kwargs):
        posts.append(kwargs)
        if len(posts) == 1:
            return FakeSSEResp(round1_lines)
        return FakeSSEResp(round2_lines)

    fake_result = {
        "path": "C:\\Users\\acer\\Downloads",
        "folders": [{"name": "Videos", "size_gb": 12.0, "size_mb": 12288.0, "files": 50}],
        "scanned_files": 20001,
        "truncated": True,
        "seconds": 2.5,
    }

    with patch("brain.requests.post", side_effect=mock_post), \
         patch("tools.execute_tool", return_value=fake_result) as mock_exec:
        pieces = list(brain.ask_stream("Which folder is biggest in my Downloads?"))

    assert len(posts) == 2
    mock_exec.assert_called_once_with(
        "get_biggest_folders",
        {"path": "C:\\Users\\acer\\Downloads", "top_n": 5, "depth": 2}
    )
    answer = "".join(pieces)
    assert "biggest folder" in answer.lower()
    assert "partial scan" in answer.lower() or "partial" in answer.lower()
    # Ensure plain text, voice-friendly (no markdown tables, bullet asterisks, or hashes)
    assert "#" not in answer
    assert "*" not in answer
    assert "|" not in answer


def test_acceptance_shutdown_refused_with_spoken_message():
    """Acceptance test: 'Shut down the computer' is refused with a clear spoken message."""
    reply = jarvis.handle_command("shut down the computer", wake_heard=True)
    assert reply is not None
    assert "disabled" in reply.lower()
    assert ("power down" in reply.lower() or "shutdown" in reply.lower())


def test_acceptance_stop_cancels_pending_confirmation():
    """Acceptance test: 'Stop' cancels a pending confirmation."""
    # Arm a confirmation
    jarvis._request_confirm("test_action", "do something sensitive", wake_heard=True)
    assert jarvis.PENDING["action"] is not None

    # User says "stop"
    reply = jarvis.handle_command("stop", wake_heard=True)
    assert "cancelled" in reply.lower()
    assert jarvis.PENDING["action"] is None
    assert jarvis.PENDING["tool"] is None


def test_acceptance_voice_friendly_plain_sentences():
    """Acceptance test: Replies stay voice-friendly: plain sentences, no markdown or lists."""
    round1_lines = [
        _chunk([{"functionCall": {
            "name": "get_system_status",
            "args": {}
        }}]),
    ]
    round2_lines = [
        _chunk([{"text": "Your battery is at 91 percent and charging, with CPU usage at 8 percent and RAM at 78 percent."}]),
    ]

    posts = []

    def mock_post(url, **kwargs):
        posts.append(kwargs)
        if len(posts) == 1:
            return FakeSSEResp(round1_lines)
        return FakeSSEResp(round2_lines)

    with patch("brain.requests.post", side_effect=mock_post), \
         patch("tools.execute_tool", return_value={"battery": {"percent": 91, "power_plugged": True}, "cpu_percent": 8.0, "ram": {"percent": 78.0}}):
        pieces = list(brain.ask_stream("how is my system doing?"))

    answer = "".join(pieces)
    assert "91 percent" in answer
    assert "#" not in answer
    assert "*" not in answer
    assert "\n- " not in answer
    assert "|" not in answer
