"""The assistant talks like a friend, not a butler.

The system prompt is what shapes the LLM's voice, so it is checked directly;
the offline fallback and the built-in command replies are checked by the words
they actually produce.
"""

from unittest.mock import patch

import pytest

import brain
import jarvis


# ---------- system prompt ----------

class TestSystemPrompt:
    def test_asks_for_short_answers(self):
        prompt = brain.SYSTEM_PROMPT.lower()
        assert "one to three" in prompt
        assert "sentences" in prompt

    def test_friendly_plain_worded_friend(self):
        prompt = brain.SYSTEM_PROMPT.lower()
        assert "friend" in prompt
        assert "plain everyday words" in prompt

    def test_no_butler_persona(self):
        prompt = brain.SYSTEM_PROMPT.lower()
        assert "butler-style" not in prompt
        assert "address your owner" not in prompt
        assert "at your service" not in prompt

    def test_keeps_the_i_dont_know_my_software_rule(self):
        prompt = brain.SYSTEM_PROMPT.lower()
        assert "no knowledge of your own software" in prompt
        assert "don't know" in prompt

    def test_forbids_repeating_the_question(self):
        assert "repeat the question" in brain.SYSTEM_PROMPT.lower()


# ---------- offline fallback ----------

class TestFallback:
    @pytest.mark.parametrize("prompt", [
        "how are you",
        "thank you",
        "who are you",
        "what is your name",
        "tell me something random",
    ])
    def test_fallback_never_says_sir(self, prompt):
        reply = brain._fallback(prompt)
        assert "sir" not in reply.lower()
        assert "madam" not in reply.lower()

    def test_fallback_stays_friendly_and_honest(self):
        reply = brain._fallback("tell me something random")
        assert "backend" in reply.lower()

    def test_ask_uses_new_fallback_when_offline(self, monkeypatch):
        # "Offline" = no keys and no local model. Patching detect_backend
        # alone is not enough any more: the chain retries on failure.
        monkeypatch.setattr(brain, "GEMINI_API_KEY", "")
        monkeypatch.setattr(brain, "GROQ_API_KEY", "")
        monkeypatch.setattr(brain, "_backend", "builtin")
        monkeypatch.setattr(brain, "_check_ollama", lambda: False)
        reply = brain.ask("how are you")
        assert "pretty good" in reply.lower()


# ---------- built-in command replies ----------

@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(jarvis, "MEMORY_FILE", str(tmp_path / "mem.json"))
    jarvis.PENDING.update(action=None, expires=0.0, wake_heard=False)
    yield
    jarvis.PENDING.update(action=None, expires=0.0, wake_heard=False)


@pytest.mark.parametrize("utterance", [
    "what time is it",
    "what day is it",
    "open notepad",
    "open the website github",
    "search google for coldplay tickets",
    "play lofi beats on youtube",
    "tell me a joke",
    "remember that I like green tea",
    "what do you remember",
    "battery",
    "shutdown the computer",
    "goodbye",
    "speak tamil",
])
def test_command_replies_never_say_sir(utterance):
    with patch.object(jarvis.subprocess, "Popen"), \
         patch.object(jarvis.subprocess, "check_output", return_value="80"), \
         patch.object(jarvis.requests, "get", side_effect=Exception("offline")), \
         patch.object(jarvis.webbrowser, "open"), \
         patch.object(jarvis.tts, "set_voice"):
        reply = jarvis.handle_command(utterance, wake_heard=True) or ""
        if utterance == "speak tamil":
            reply = jarvis._maybe_language_switch(utterance) or ""
    assert "sir" not in reply.lower()
    assert "madam" not in reply.lower()


def test_confirmation_prompts_never_say_sir():
    prompt = jarvis._request_confirm("shutdown", "power down this machine",
                                     wake_heard=True)
    assert "sir" not in prompt.lower()
    assert "confirm" in prompt.lower()
