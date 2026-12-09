"""Tests for language switching and sentence-streaming TTS."""

from unittest.mock import patch

import pytest

import jarvis
import tts


@pytest.fixture(autouse=True)
def reset_lang():
    jarvis.LANG.update({"stt": "en-US", "tts": "en-GB-RyanNeural"})
    tts.set_voice("en-GB-RyanNeural")
    yield
    jarvis.LANG.update({"stt": "en-US", "tts": "en-GB-RyanNeural"})
    tts.set_voice("en-GB-RyanNeural")


class TestLanguageSwitch:
    def test_speak_tamil_switches_stt_and_keeps_ryan_voice(self):
        with patch.object(tts, "set_voice") as sv:
            reply = jarvis._maybe_language_switch("speak tamil")
        assert reply and "tamil" in reply.lower()
        assert jarvis.LANG["stt"] == "ta-IN"
        assert jarvis.LANG["tts"] == "en-GB-RyanNeural"
        sv.assert_called_once_with("en-GB-RyanNeural")

    def test_speak_english_restores_across_natural_phrasings(self):
        jarvis._maybe_language_switch("switch to tamil")
        assert jarvis.LANG["stt"] == "ta-IN"
        with patch.object(tts, "set_voice") as sv:
            reply = jarvis._maybe_language_switch("change the language into english")
        assert reply and "english" in reply.lower()
        assert jarvis.LANG["stt"] == "en-US"
        assert jarvis.LANG["tts"] == "en-GB-RyanNeural"
        sv.assert_called_once_with("en-GB-RyanNeural")

    def test_unrelated_text_ignored(self):
        assert jarvis._maybe_language_switch("what is the weather") is None
        assert jarvis.LANG["stt"] == "en-US"

    def test_switch_is_logged(self, tmp_path, monkeypatch):
        monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
        jarvis._maybe_language_switch("speak tamil")
        content = open(jarvis.LOG_FILE).read()
        assert "lang:tamil" in content


class FakeClip:
    def __init__(self, text):
        self.text = text


@pytest.fixture
def spoken(monkeypatch):
    """Record each sentence handed to playback, with no audio or network."""
    said = []
    monkeypatch.setattr(tts, "prefetch", lambda text: FakeClip(text))
    monkeypatch.setattr(jarvis, "speak_clip", lambda clip: said.append(clip.text))
    monkeypatch.setattr(jarvis, "_remember_turn", lambda *a, **k: None)
    monkeypatch.setattr(jarvis.brain, "backend_name", lambda: "test")
    return said


class TestStreamingSplitter:
    def test_sentences_spoken_individually(self, spoken):
        chunks = iter(["Good day, sir. ", "An API is a set of rules. ", "Shall I explain further?"])
        with patch("brain.ask_stream", return_value=chunks):
            jarvis.speak_brain_answer("explain api")
        # Each complete sentence should be its own playback call.
        assert len(spoken) == 3
        assert spoken[0].startswith("Good day")
        assert spoken[-1].startswith("Shall I")

    def test_trailing_fragment_without_punctuation(self, spoken):
        chunks = iter(["No punctuation here"])
        with patch("brain.ask_stream", return_value=chunks):
            jarvis.speak_brain_answer("hi")
        assert spoken == ["No punctuation here"]

    def test_chunk_split_mid_sentence_buffers(self, spoken):
        # Sentence boundary arriving across chunk boundary must still split once.
        chunks = iter(["First part of sentence", ". Second sentence."])
        with patch("brain.ask_stream", return_value=chunks):
            jarvis.speak_brain_answer("q")
        assert spoken == ["First part of sentence.", "Second sentence."]
