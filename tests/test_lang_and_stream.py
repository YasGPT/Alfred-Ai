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
    def test_speak_tamil_switches_stt_and_voice(self):
        with patch.object(tts, "set_voice") as sv:
            reply = jarvis._maybe_language_switch("speak tamil")
        assert reply and "tamil" in reply.lower()
        assert jarvis.LANG["stt"] == "ta-IN"
        assert jarvis.LANG["tts"] == "ta-IN-ValluvarNeural"
        sv.assert_called_once_with("ta-IN-ValluvarNeural")

    def test_speak_english_restores(self):
        jarvis._maybe_language_switch("speak tamil")
        with patch.object(tts, "set_voice") as sv:
            reply = jarvis._maybe_language_switch("speak english")
        assert reply and "english" in reply.lower()
        assert jarvis.LANG["stt"] == "en-US"
        sv.assert_called_once()

    def test_unrelated_text_ignored(self):
        assert jarvis._maybe_language_switch("what is the weather") is None
        assert jarvis.LANG["stt"] == "en-US"

    def test_switch_is_logged(self, tmp_path, monkeypatch):
        monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
        jarvis._maybe_language_switch("speak tamil")
        content = open(jarvis.LOG_FILE).read()
        assert "lang:tamil" in content


class TestStreamingSplitter:
    def test_sentences_spoken_individually(self):
        chunks = iter(["Good day, sir. ", "An API is a set of rules. ", "Shall I explain further?"])
        spoken = []
        with patch("brain.ask_stream", return_value=chunks), \
             patch.object(jarvis, "speak", side_effect=spoken.append), \
             patch.object(jarvis, "_remember_turn"):
            jarvis.speak_brain_answer("explain api")
        # Each complete sentence should be its own speak() call.
        assert len(spoken) == 3
        assert spoken[0].startswith("Good day")
        assert spoken[-1].startswith("Shall I")

    def test_trailing_fragment_without_punctuation(self):
        chunks = iter(["No punctuation here"])
        spoken = []
        with patch("brain.ask_stream", return_value=chunks), \
             patch.object(jarvis, "speak", side_effect=spoken.append), \
             patch.object(jarvis, "_remember_turn"):
            jarvis.speak_brain_answer("hi")
        assert spoken == ["No punctuation here"]

    def test_chunk_split_mid_sentence_buffers(self):
        # Sentence boundary arriving across chunk boundary must still split once.
        chunks = iter(["First part of sentence", ". Second sentence."])
        spoken = []
        with patch("brain.ask_stream", return_value=chunks), \
             patch.object(jarvis, "speak", side_effect=spoken.append), \
             patch.object(jarvis, "_remember_turn"):
            jarvis.speak_brain_answer("q")
        assert spoken == ["First part of sentence.", "Second sentence."]
