"""On 429/503: retry once, next model, then Groq, then Ollama, then built-in.

No key and no network: the streams are faked and the retry wait is recorded,
not slept.
"""

import json
from unittest.mock import patch

import pytest

import brain
import jarvis


class FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code


class HttpError(Exception):
    """Looks like requests.HTTPError from raise_for_status()."""

    def __init__(self, status_code):
        super().__init__(f"{status_code} Server Error for url: https://gemini/x")
        self.response = FakeResponse(status_code)


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    slept = []
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(brain, "GROQ_API_KEY", "")
    monkeypatch.setattr(brain, "BRAIN_PRIMARY", "auto")
    monkeypatch.setattr(brain, "GEMINI_MODEL", "gemini-a")
    monkeypatch.setattr(brain, "GEMINI_MODELS", "gemini-a,gemini-b")
    monkeypatch.setattr(brain, "GEMINI_RETRY_DELAY", 1.0)
    monkeypatch.setattr(brain, "_sleep", slept.append)
    monkeypatch.setattr(brain, "_check_ollama", lambda: False)
    monkeypatch.setattr(brain, "_backend", "gemini")
    monkeypatch.setattr(brain, "LAST_ANSWER", {
        "backend": None, "model": None, "retries": 0,
        "failed": [], "partial": False,
    })
    monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
    return slept


def scripted(plan, calls):
    """A fake Gemini stream: `plan[model]` is a list of behaviours per attempt."""
    def stream(prompt, history, model=None, timeout=30):
        calls.append(model)
        behaviour = plan[model].pop(0)
        if isinstance(behaviour, Exception):
            raise behaviour
        for piece in behaviour:
            yield piece
    return stream


# ---------- retry ----------

def test_503_retries_the_same_model_once_then_uses_it(setup, monkeypatch):
    slept = setup
    calls = []
    monkeypatch.setattr(brain, "_chat_gemini_stream",
                        scripted({"gemini-a": [HttpError(503), ["answered"]]},
                                 calls))
    assert "".join(brain.ask_stream("q")) == "answered"
    assert calls == ["gemini-a", "gemini-a"]        # one retry, same model
    assert slept == [1.0]
    assert brain.LAST_ANSWER["model"] == "gemini-a"
    assert brain.LAST_ANSWER["retries"] == 1


def test_429_twice_moves_to_the_next_model(setup, monkeypatch):
    slept = setup
    calls = []
    monkeypatch.setattr(brain, "_chat_gemini_stream", scripted({
        "gemini-a": [HttpError(429), HttpError(429)],
        "gemini-b": [["second model here"]],
    }, calls))
    assert "".join(brain.ask_stream("q")) == "second model here"
    assert calls == ["gemini-a", "gemini-a", "gemini-b"]
    assert slept == [1.0]                            # only one retry, not two
    assert brain.LAST_ANSWER["model"] == "gemini-b"
    assert brain.LAST_ANSWER["retries"] == 1


def test_404_skips_to_the_next_model_without_waiting(setup, monkeypatch):
    slept = setup
    calls = []
    monkeypatch.setattr(brain, "_chat_gemini_stream", scripted({
        "gemini-a": [HttpError(404)],
        "gemini-b": [["ok"]],
    }, calls))
    assert "".join(brain.ask_stream("q")) == "ok"
    assert calls == ["gemini-a", "gemini-b"]
    assert slept == []


def test_empty_stream_tries_the_next_model(setup, monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_MODELS", "gemini-a,gemini-b")
    calls = []

    def stream(prompt, history, model=None, timeout=30):
        calls.append(model)
        if model == "gemini-a":
            return iter([])
        return iter(["text"])

    monkeypatch.setattr(brain, "_chat_gemini_stream", stream)
    assert "".join(brain.ask_stream("q")) == "text"
    assert calls == ["gemini-a", "gemini-b"]


# ---------- the rest of the chain ----------

def test_all_models_failing_falls_back_to_groq(setup, monkeypatch):
    monkeypatch.setattr(brain, "GROQ_API_KEY", "groq-key")
    monkeypatch.setattr(brain, "GROQ_MODEL", "llama-test")
    calls = []
    groq_args = []
    monkeypatch.setattr(brain, "_chat_gemini_stream", scripted({
        "gemini-a": [HttpError(503), HttpError(503)],
        "gemini-b": [HttpError(503), HttpError(503)],
    }, calls))

    def mock_groq_stream(prompt, history, is_fallback=False):
        groq_args.append(is_fallback)
        return iter(["groq ", "says hi"])

    monkeypatch.setattr(brain, "_chat_groq_stream", mock_groq_stream)
    reply = "".join(brain.ask_stream("q"))
    assert brain.FALLBACK_SPOKEN_ALERT in reply
    assert "groq says hi" in reply
    assert groq_args == [True]
    assert brain.LAST_ANSWER["backend"] == "groq"
    assert brain.LAST_ANSWER["model"] == "llama-test"


def test_groq_failure_falls_back_to_ollama(setup, monkeypatch):
    monkeypatch.setattr(brain, "GROQ_API_KEY", "groq-key")
    monkeypatch.setattr(brain, "_chat_gemini_stream",
                        lambda *a, **k: (_ for _ in ()).throw(HttpError(503)))
    monkeypatch.setattr(brain, "_check_ollama", lambda: True)

    def groq_boom(prompt, history, **k):
        raise ConnectionError("groq down")

    ollama_args = []

    def mock_ollama_stream(prompt, history, is_fallback=False):
        ollama_args.append(is_fallback)
        return iter(["local answer"])

    monkeypatch.setattr(brain, "_chat_groq_stream", groq_boom)
    monkeypatch.setattr(brain, "_chat_ollama_stream", mock_ollama_stream)
    reply = "".join(brain.ask_stream("q"))
    assert brain.FALLBACK_SPOKEN_ALERT in reply
    assert "local answer" in reply
    assert ollama_args == [True]
    assert brain.LAST_ANSWER["backend"] == "ollama"


def test_everything_failing_gives_the_builtin_answer(setup, monkeypatch):
    monkeypatch.setattr(brain, "_chat_gemini_stream",
                        lambda *a, **k: (_ for _ in ()).throw(HttpError(503)))
    reply = "".join(brain.ask_stream("tell me something"))
    assert brain.FALLBACK_SPOKEN_ALERT in reply
    assert "can't reach my AI backend" in reply
    assert brain.LAST_ANSWER["backend"] == "builtin"
    assert any("503" in f for f in brain.LAST_ANSWER["failed"])


def test_fallback_system_note_included_when_fallback():
    msgs_normal = brain._build_messages("hi", None, is_fallback=False)
    assert brain.FALLBACK_SYSTEM_NOTE not in msgs_normal[0]["content"]

    msgs_fallback = brain._build_messages("hi", None, is_fallback=True)
    assert brain.FALLBACK_SYSTEM_NOTE in msgs_fallback[0]["content"]
    assert "NO tools" in msgs_fallback[0]["content"]


def test_no_fallback_alert_when_gemini_not_configured(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "")
    monkeypatch.setattr(brain, "GROQ_API_KEY", "groq-key")
    monkeypatch.setattr(brain, "_chat_groq_stream",
                        lambda prompt, history, **k: iter(["groq only"]))
    reply = "".join(brain.ask_stream("q"))
    assert brain.FALLBACK_SPOKEN_ALERT not in reply
    assert reply == "groq only"


def test_failure_details_never_carry_the_key(setup, monkeypatch):
    def leaky(prompt, history, model=None, timeout=30):
        raise HttpError(503)
        yield

    monkeypatch.setattr(brain, "GEMINI_API_KEY", "sk-leak-123")
    monkeypatch.setattr(brain, "_chat_gemini_stream", leaky)
    "".join(brain.ask_stream("q"))
    assert "sk-leak-123" not in json.dumps(brain.LAST_ANSWER)


# ---------- half an answer is not spliced ----------

def test_partial_answer_is_not_restarted_on_the_next_model(setup, monkeypatch):
    calls = []

    def stream(prompt, history, model=None, timeout=30):
        calls.append(model)
        if model == "gemini-a":
            yield "Half an "
            raise HttpError(503)
        yield "not used"

    monkeypatch.setattr(brain, "_chat_gemini_stream", stream)
    assert "".join(brain.ask_stream("q")) == "Half an "
    assert calls == ["gemini-a"]
    assert brain.LAST_ANSWER["partial"] is True


# ---------- configuration and reporting ----------

def test_model_list_defaults_to_the_configured_model(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_MODELS", "")
    monkeypatch.setattr(brain, "GEMINI_MODEL", "gemini-only")
    assert brain.gemini_models() == ["gemini-only"]


def test_model_list_is_parsed_and_trimmed(monkeypatch):
    monkeypatch.setattr(brain, "GEMINI_MODELS", " a , b ,, c ")
    assert brain.gemini_models() == ["a", "b", "c"]


def test_backend_name_reports_the_model_that_answered():
    brain.LAST_ANSWER.update(backend="gemini", model="gemini-b")
    assert brain.backend_name() == "Gemini (gemini-b)"


def test_log_entry_records_backend_model_and_retries(setup, monkeypatch):
    monkeypatch.setattr(jarvis, "speak_brain_answer", lambda text: None)
    brain.LAST_ANSWER.update(backend="gemini", model="gemini-b", retries=1)

    assert jarvis.answer_utterance("what is an api", wake_heard=True) == "brain"

    entry = json.loads(open(jarvis.LOG_FILE, encoding="utf-8").read().splitlines()[-1])
    assert entry["action"] == "brain"
    assert entry["backend"] == "gemini"
    assert entry["model"] == "gemini-b"
    assert entry["retries"] == 1
