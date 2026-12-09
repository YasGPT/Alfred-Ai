"""Scenario tests for shared intelligence, multilingual Tanglish, provider routing, and tiered memory."""

import json
import pytest

import brain
import intelligence
import jarvis


class _HttpErr(Exception):
    def __init__(self, code: int):
        super().__init__(f"{code} error for key=SECRET_ABC")
        self.response = type("Resp", (), {"status_code": code})()


@pytest.fixture(autouse=True)
def isolated_desktop(tmp_path, monkeypatch):
    monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(jarvis, "MEMORY_FILE", str(tmp_path / "memory.json"))
    monkeypatch.setattr(jarvis, "_REPO_MEMORY_FILE", str(tmp_path / "repo_mem.json"))
    jarvis.HISTORY.clear()
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "gem-secret-999")
    monkeypatch.setattr(brain, "GROQ_API_KEY", "gsk_secret_999")
    monkeypatch.setattr(brain, "OPENAI_API_KEY", "")
    monkeypatch.setattr(brain, "DASHSCOPE_API_KEY", "")
    monkeypatch.setattr(brain, "_check_ollama", lambda: False)
    monkeypatch.setattr(brain, "_sleep", lambda _s: None)
    yield


def test_tanglish_and_tamil_language_detection_and_guidance():
    assert intelligence.detect_user_language("machan REST API explain pannu") == "tanglish"
    assert intelligence.detect_user_language("வணக்கம் நண்பா") == "ta"
    assert intelligence.detect_user_language("Explain Python decorators") == "en"

    guidance = intelligence.build_language_guidance("tanglish", "en", roman_only_for_tts=True)
    assert "Tanglish" in guidance


def test_conversation_context_and_followup_passed_through_desktop_history(monkeypatch):
    seen_histories = []

    def fake_ask_stream(prompt, history=None, **kw):
        seen_histories.append(list(history or []))
        if "CEO of Google" in prompt:
            yield "Sundar Pichai is the CEO of Google."
        else:
            assert any("Sundar Pichai" in m["content"] for m in (history or []))
            yield "He was born in 1972."

    monkeypatch.setattr(brain, "ask_stream", fake_ask_stream)
    monkeypatch.setattr(brain, "backend_name", lambda: "test")
    monkeypatch.setattr(jarvis.tts, "prefetch", lambda txt: type("C", (), {"text": txt})())
    monkeypatch.setattr(jarvis, "speak_clip", lambda clip: None)

    jarvis.answer_utterance("Who is the CEO of Google?", wake_heard=True)
    jarvis.answer_utterance("How old is he?", wake_heard=True)
    assert len(seen_histories) == 2
    assert len(seen_histories[1]) == 2


def test_groq_primary_retries_timeout_and_falls_back_to_gemini_then_raises_on_all_failed(monkeypatch):
    calls = []

    def groq_timeout(*a, **k):
        calls.append("groq")
        raise TimeoutError("groq timed out gsk_secret_999")

    def gemini_ok(*a, **k):
        calls.append("gemini")
        yield "   \n"  # leading whitespace before content
        yield "Recovered answer"

    monkeypatch.setattr(brain, "_chat_groq_stream", groq_timeout)
    monkeypatch.setattr(brain, "_chat_gemini_stream", gemini_ok)

    out = brain.ask("hello", primary="groq", raise_on_failure=True)
    assert "Recovered answer" in out
    assert brain.FALLBACK_SPOKEN_ALERT in out
    # Groq retried once before failing over to Gemini
    assert calls == ["groq", "groq", "gemini"]

    # Blank-only stream + failing fallback raises AllProvidersFailedError when raise_on_failure=True
    monkeypatch.setattr(brain, "_chat_gemini_stream", lambda *a, **k: iter(["   \n  "]))
    with pytest.raises(brain.AllProvidersFailedError) as exc_info:
        brain.ask("hello", primary="groq", raise_on_failure=True)
    assert "gsk_secret_999" not in str(exc_info.value)
    assert "gem-secret-999" not in json.dumps(brain.get_provider_diagnostics())


def test_non_retryable_400_skips_retry_and_respects_temperature(monkeypatch):
    temps = []
    attempts = []

    def fake_post(url, **kwargs):
        temps.append(kwargs["json"]["temperature"])
        attempts.append(url)
        raise _HttpErr(400)

    monkeypatch.setattr(brain.requests, "post", fake_post)
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "")
    reply = brain.ask("bad", primary="groq", temperature=0.25)
    assert "can't reach my AI backend" in reply
    # 400 is not retryable -> called once (not twice)
    assert len(attempts) == 1
    assert temps == [0.25]


def test_memory_relevance_secret_rejection_and_conflict_update():
    jarvis.handle_command("remember my password is hunter2", wake_heard=True)
    jarvis.handle_command("remember my otp is 123456", wake_heard=True)
    jarvis.handle_command("remember my favorite language is Java", wake_heard=True)
    jarvis.handle_command("remember I am preparing for Java Spring Boot interviews", wake_heard=True)
    jarvis.handle_command("remember I enjoy cricket", wake_heard=True)
    # Contradictory update replaces previous single-slot preference cleanly
    jarvis.handle_command("remember my favorite language is Python", wake_heard=True)

    mem = jarvis.load_memory()
    facts = [m["fact"] for m in mem]
    assert all("hunter2" not in f and "123456" not in f for f in facts)
    assert "my favorite language is java" not in facts
    assert "my favorite language is python" in facts

    ranked = intelligence.select_relevant_memories(mem, "help me with Spring Boot project", limit=2, text_key="fact")
    assert any("spring boot" in r["fact"].lower() for r in ranked)
