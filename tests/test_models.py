"""Gemini model discovery and the --models comparison mode.

The API is faked: no key is used and no request leaves the machine.
"""

from unittest.mock import patch

import pytest

import brain
import jarvis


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


def _models_payload():
    return {
        "models": [
            {
                "name": "models/gemini-3.5-flash-lite",
                "supportedGenerationMethods": ["generateContent", "countTokens"],
            },
            {
                "name": "models/gemini-3.5-flash",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/gemini-3-pro-image",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/gemini-3.8-flash-tts",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/text-embedding-004",
                "supportedGenerationMethods": ["embedContent"],
            },
        ]
    }


# ---------- listing ----------

def test_lists_only_text_chat_models(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "test-key")
    with patch.object(brain.requests, "get",
                      return_value=FakeResp(payload=_models_payload())) as get:
        names = brain.list_gemini_models()
    assert names == ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
    assert get.call_args[1]["params"] == {"pageSize": 200}
    assert get.call_args[1]["headers"]["x-goog-api-key"] == "test-key"


def test_listing_keeps_non_chat_models_when_asked(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "test-key")
    with patch.object(brain.requests, "get", return_value=FakeResp(payload=_models_payload())):
        names = brain.list_gemini_models(chat_only=False)
    assert "gemini-3-pro-image" in names
    assert "text-embedding-004" not in names   # no generateContent


def test_listing_without_a_key_is_an_error(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "")
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        brain.list_gemini_models()


def test_default_bench_models_are_flash_family_plus_configured(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(brain, "GEMINI_MODEL", "gemini-4-carbon")
    with patch.object(brain.requests, "get", return_value=FakeResp(payload=_models_payload())):
        models = brain.default_bench_models()
    assert "gemini-3.5-flash" in models
    assert "gemini-3.5-flash-lite" in models
    assert "gemini-4-carbon" in models          # the configured one is always tested


# ---------- the reply stream honours the chosen model ----------

def test_stream_uses_the_model_it_is_given(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "test-key")
    lines = [
        b'data: {"candidates":[{"content":{"parts":[{"text":"An API is "}]}}]}',
        b'data: {"candidates":[{"content":{"parts":[{"text":"a contract."}]}}]}',
    ]
    with patch.object(brain.requests, "post", return_value=FakeResp(lines=lines)) as post:
        text = "".join(brain._chat_gemini_stream("what is an api", None,
                                                 model="gemini-3.5-flash"))
    assert text == "An API is a contract."
    assert "gemini-3.5-flash:streamGenerateContent" in post.call_args[0][0]


def test_stream_keeps_every_part_of_a_chunk(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "test-key")
    lines = [
        b'data: {"candidates":[{"content":{"parts":[{"text":"First half, "},{"text":"second half."}]}}]}',
    ]
    with patch.object(brain.requests, "post", return_value=FakeResp(lines=lines)):
        text = "".join(brain._chat_gemini_stream("q", None, model="m"))
    assert text == "First half, second half."


def test_stream_skips_hidden_thinking_parts(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "test-key")
    lines = [
        b'data: {"candidates":[{"content":{"parts":[{"text":"weigh the options","thought":true},{"text":"The answer."}]}}]}',
        b'data: {"candidates":[{"content":{"parts":[{"thoughtSignature":"abc"}]}}]}',
    ]
    with patch.object(brain.requests, "post", return_value=FakeResp(lines=lines)):
        text = "".join(brain._chat_gemini_stream("q", None, model="m"))
    assert text == "The answer."


# ---------- benchmarking ----------

def test_bench_model_times_first_token_and_total():
    def fake_stream(prompt, history, model=None, timeout=30, **options):
        yield "Hello "
        yield "there."

    with patch.object(brain, "_chat_gemini_stream", fake_stream):
        result = brain.bench_model("gemini-3.5-flash", "hi")
    assert result["error"] is None
    assert result["reply"] == "Hello there."
    assert result["chars"] == 12
    assert result["ttft"] is not None
    assert result["total"] >= result["ttft"]


def test_bench_model_records_failures_without_raising():
    def boom(*args, **kwargs):
        raise RuntimeError("model is not available")

    with patch.object(brain, "_chat_gemini_stream", boom):
        result = brain.bench_model("gemini-nope", "hi")
    assert result["error"] and "not available" in result["error"]
    assert result["reply"] == ""


def test_bench_model_never_prints_the_api_key(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "secret-key-value")

    def boom(*args, **kwargs):
        raise RuntimeError(
            "503 Server Error for url: https://host/v1beta/models/x"
            ":streamGenerateContent?alt=sse&key=secret-key-value"
        )

    with patch.object(brain, "_chat_gemini_stream", boom):
        result = brain.bench_model("gemini-x", "hi")
    assert "secret-key-value" not in result["error"]
    assert "<redacted>" in result["error"]
    assert "503" in result["error"]


def test_redact_leaves_ordinary_text_alone():
    assert brain._redact("ReadTimeout: connection timed out") == \
        "ReadTimeout: connection timed out"


def test_bench_model_flags_an_empty_reply():
    with patch.object(brain, "_chat_gemini_stream", lambda *a, **k: iter([])):
        result = brain.bench_model("gemini-quiet", "hi")
    assert result["error"] == "empty reply"


# ---------- the CLI mode ----------

def test_models_mode_lists_and_marks_the_active_model(monkeypatch, capsys):
    monkeypatch.setattr(brain, "GEMINI_MODEL", "gemini-3.5-flash")
    monkeypatch.setattr(brain, "list_gemini_models",
                        lambda: ["gemini-3.5-flash", "gemini-3.5-flash-lite"])
    jarvis._models_mode(["jarvis.py", "--models"])
    out = capsys.readouterr().out
    assert "2 text models" in out
    assert "gemini-3.5-flash-lite" in out
    assert "* gemini-3.5-flash" in out


def test_models_mode_test_runs_the_named_models(monkeypatch, capsys):
    calls = []

    def fake_bench(model, prompt):
        calls.append((model, prompt))
        return {"model": model, "ttft": 0.5, "total": 1.0, "chars": 7,
                "reply": "an answer", "error": None}

    monkeypatch.setattr(brain, "bench_model", fake_bench)
    jarvis._models_mode(["jarvis.py", "--models", "test", "what is an api",
                         "gemini-3.5-flash", "gemini-3.5-flash-lite"])
    out = capsys.readouterr().out
    assert calls == [("gemini-3.5-flash", "what is an api"),
                     ("gemini-3.5-flash-lite", "what is an api")]
    assert "Fastest first:" in out
    assert "ttft=0.50s" in out
    assert "an answer" in out


def test_models_mode_reports_a_failed_model(monkeypatch, capsys):
    monkeypatch.setattr(brain, "bench_model", lambda model, prompt: {
        "model": model, "ttft": None, "total": 0.2, "chars": 0,
        "reply": "", "error": "RuntimeError: 404 not found",
    })
    jarvis._models_mode(["jarvis.py", "--models", "test", "hi", "gemini-gone"])
    out = capsys.readouterr().out
    assert "FAILED" in out
    assert "Failed: gemini-gone" in out
