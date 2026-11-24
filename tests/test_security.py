"""The Gemini key travels in a header, and cannot reach a URL, a print or a log.

Google's docs require x-goog-api-key on Gemini requests
(ai.google.dev/gemini-api/docs/api-overview) and warn that a key in the query
string leaks through URL scans, proxies and error messages
(docs.cloud.google.com/docs/authentication/api-keys-best-practices).
"""

from unittest.mock import patch

import pytest

import brain
import jarvis

KEY = "sk-test-SECRET-1234567890"


class FakeResp:
    def __init__(self, payload=None, lines=None):
        self._payload = payload
        self._lines = lines or []

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload

    def iter_lines(self):
        return iter(self._lines)


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", KEY)
    monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
    yield


# ---------- what goes over the wire ----------

def test_stream_request_sends_the_key_in_a_header_only():
    lines = [b'data: {"candidates":[{"content":{"parts":[{"text":"hi"}]}}]}']
    with patch.object(brain.requests, "post",
                      return_value=FakeResp(lines=lines)) as post:
        text = "".join(brain._chat_gemini_stream("q", None, model="gemini-x"))
    url = post.call_args[0][0]
    kwargs = post.call_args[1]
    assert text == "hi"
    assert KEY not in url
    assert "key=" not in url
    assert url.endswith(":streamGenerateContent?alt=sse")
    assert kwargs["headers"]["x-goog-api-key"] == KEY
    assert not kwargs.get("params")


def test_model_listing_sends_the_key_in_a_header_only():
    with patch.object(brain.requests, "get",
                      return_value=FakeResp(payload={"models": []})) as get:
        brain.list_gemini_models()
    url = get.call_args[0][0]
    kwargs = get.call_args[1]
    assert kwargs["headers"]["x-goog-api-key"] == KEY
    assert KEY not in url
    assert "key" not in kwargs["params"]


def test_the_key_is_never_in_a_request_url_even_when_it_errors():
    class Boom(Exception):
        pass

    def fake_post(url, **kwargs):
        # A real requests exception repeats the URL it failed on.
        raise Boom(f"connection failed for {url}")

    with patch.object(brain.requests, "post", fake_post):
        result = brain.bench_model("gemini-x", "hi")
    assert result["error"]
    assert KEY not in result["error"]
    assert KEY not in result["reply"]


# ---------- redaction of anything that still carries it ----------

def test_redact_hides_a_key_quoted_in_a_header_or_url():
    text = (
        "HTTPError: 403 for https://h/v1beta/models/x?alt=sse&key=" + KEY +
        " headers={'x-goog-api-key': '" + KEY + "'}"
    )
    cleaned = brain._redact(text)
    assert KEY not in cleaned
    assert "<redacted>" in cleaned
    assert "403" in cleaned


def test_redact_catches_a_rotated_key_not_in_the_env(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "")
    cleaned = brain._redact("url?alt=sse&key=sk-live-someothervalue")
    assert "sk-live-someothervalue" not in cleaned


# ---------- prints ----------

def test_models_listing_error_prints_without_the_key(monkeypatch, capsys):
    def boom():
        raise RuntimeError(f"401 for url: https://h/v1beta/models?key={KEY}")

    monkeypatch.setattr(brain, "list_gemini_models", boom)
    jarvis._models_mode(["jarvis.py", "--models"])
    out = capsys.readouterr().out
    assert "Couldn't list Gemini models" in out
    assert KEY not in out


def test_models_compare_error_prints_without_the_key(monkeypatch, capsys):
    def boom():
        raise RuntimeError(f"401 for url: https://h/v1beta/models?key={KEY}")

    monkeypatch.setattr(brain, "default_bench_models", boom)
    jarvis._models_mode(["jarvis.py", "--models", "test"])
    out = capsys.readouterr().out
    assert KEY not in out


# ---------- the log file ----------

def test_log_file_never_contains_the_key(monkeypatch):
    jarvis._log(
        "what is my name",
        "brain",
        error=f"ReadTimeout for https://h/v1beta/models/x?alt=sse&key={KEY}",
        headers={"x-goog-api-key": KEY},
    )
    written = open(jarvis.LOG_FILE, encoding="utf-8").read()
    assert KEY not in written
    assert "<redacted>" in written
    assert "what is my name" in written     # the rest of the line survives


def test_log_file_keeps_normal_entries_untouched(monkeypatch):
    jarvis._log("search google for thinkpads", "command", rule="web_search")
    entry = json_load(jarvis.LOG_FILE)
    assert entry["action"] == "command"
    assert entry["rule"] == "web_search"


def json_load(path):
    import json
    return json.loads(open(path, encoding="utf-8").read().strip().splitlines()[-1])
