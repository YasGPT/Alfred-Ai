"""Per-turn timing, and speaking one sentence while the next is synthesized.

No microphone, no audio and no network: the recognizer, the synth stage and
the playback stage are replaced with stand-ins, and time is a fake clock.
"""

import threading
import types
from unittest.mock import patch

import pytest

import jarvis
import tts


class Clock:
    def __init__(self, start=100.0):
        self.now = start

    def time(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(jarvis, "MEMORY_FILE", str(tmp_path / "mem.json"))
    monkeypatch.setattr(jarvis, "LAST_TIMING", {"stt": None})
    monkeypatch.setattr(jarvis.brain, "LAST_ANSWER", {"retries": 0})
    monkeypatch.setattr(jarvis.config, "VAD_ENABLED", False)
    yield


class FakeSource:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeRecognizer:
    """A recognizer whose transcription takes a quarter of a second."""

    def __init__(self, clock, transcript="what time is it", stt_cost=0.25):
        self.pause_threshold = 1.1
        self.non_speaking_duration = 0.5
        self.dynamic_energy_threshold = False
        self.energy_threshold = 800.0
        self._clock = clock
        self._transcript = transcript
        self._stt_cost = stt_cost

    def listen(self, source, timeout=None, phrase_time_limit=None):
        return "AUDIO"

    def recognize_google(self, audio, language="en-US"):
        self._clock.advance(self._stt_cost)
        return self._transcript


# ---------- STT time ----------

def test_listen_times_transcription_only(monkeypatch, capsys):
    clock = Clock()
    monkeypatch.setattr(jarvis, "time", types.SimpleNamespace(time=clock.time))
    rec = FakeRecognizer(clock, stt_cost=0.40)

    result = jarvis.listen(rec, FakeSource(), always_on=True)

    assert result.reason == "heard"
    assert jarvis.LAST_TIMING["stt"] == pytest.approx(0.40)
    line = [l for l in capsys.readouterr().out.splitlines() if l.startswith("[listen]")][0]
    assert "stt=0.40s" in line


def test_listen_leaves_stt_time_alone_when_nothing_was_heard(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(jarvis, "time", types.SimpleNamespace(time=clock.time))
    rec = FakeRecognizer(clock)

    class Silent(FakeRecognizer):
        def listen(self, source, timeout=None, phrase_time_limit=None):
            raise jarvis.sr.WaitTimeoutError()

    jarvis.listen(Silent(clock), FakeSource(), always_on=True)
    assert jarvis.LAST_TIMING["stt"] is None


# ---------- the [timing] line ----------

def test_timing_line_reports_every_stage():
    line = jarvis._timing_line(0.4, 0.9, 3.1, 5.05, "Gemini (gemini-3.5-flash-lite)")
    assert line == (
        "[timing] stt=0.40s first_token=0.90s first_audio=3.10s "
        "total=5.05s backend=Gemini (gemini-3.5-flash-lite) retries=0"
    )


def test_timing_line_shows_how_many_retries_it_took():
    line = jarvis._timing_line(None, 1.0, 2.0, 3.0, "Gemini (gemini-b)", 1)
    assert line.endswith("backend=Gemini (gemini-b) retries=1")


def test_timing_line_marks_missing_values_not_as_zero():
    line = jarvis._timing_line(None, None, None, 0.5, "built-in")
    assert "stt=n/a" in line
    assert "first_token=n/a" in line
    assert "first_audio=n/a" in line


def test_brain_answer_prints_one_timing_line(monkeypatch, capsys):
    clock = Clock()
    monkeypatch.setattr(jarvis, "time", types.SimpleNamespace(time=clock.time))
    jarvis.LAST_TIMING["stt"] = 0.35
    monkeypatch.setattr(jarvis.brain, "backend_name", lambda: "Gemini (test-model)")
    monkeypatch.setattr(tts, "prefetch", lambda text: text)
    monkeypatch.setattr(jarvis, "_remember_turn", lambda *a, **k: None)

    def fake_play(clip):
        clock.advance(1.0)          # a sentence takes a second to speak

    monkeypatch.setattr(jarvis, "speak_clip", fake_play)

    def tokens():
        clock.advance(0.5)          # time to first token
        yield "First sentence. "
        clock.advance(0.5)
        yield "Second one."

    monkeypatch.setattr(jarvis.brain, "ask_stream", lambda *a, **k: tokens())

    jarvis.speak_brain_answer("hello")

    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("[timing]")]
    assert len(lines) == 1
    line = lines[0]
    assert "stt=0.35s" in line
    assert "first_token=0.50s" in line
    assert "first_audio=1.00s" in line
    assert "total=3.00s" in line
    assert "backend=Gemini (test-model)" in line


# ---------- the next sentence is synthesized while one plays ----------

def test_next_sentence_is_prefetched_before_the_current_one_plays(monkeypatch):
    events = []

    class FakeClip:
        def __init__(self, text):
            self.text = text

    def fake_prefetch(text):
        events.append(("prefetch", text))
        return FakeClip(text)

    def fake_play(clip):
        events.append(("play", clip.text))

    monkeypatch.setattr(tts, "prefetch", fake_prefetch)
    monkeypatch.setattr(jarvis, "speak_clip", fake_play)
    monkeypatch.setattr(jarvis, "_remember_turn", lambda *a, **k: None)
    monkeypatch.setattr(jarvis.brain, "backend_name", lambda: "test")
    monkeypatch.setattr(jarvis.brain, "ask_stream",
                        lambda *a, **k: iter(["One. ", "Two. ", "Three."]))

    jarvis.speak_brain_answer("q")

    order = [e for e in events]
    assert order == [
        ("prefetch", "One."),
        ("prefetch", "Two."),
        ("play", "One."),
        ("prefetch", "Three."),
        ("play", "Two."),
        ("play", "Three."),
    ]


# ---------- prefetch really renders in the background ----------

def test_prefetch_returns_before_synthesis_finishes(tmp_path, monkeypatch):
    gate = threading.Event()
    path = str(tmp_path / "clip.mp3")

    def slow_synth(text):
        gate.wait(2.0)
        return path

    monkeypatch.setattr(tts, "_synthesize_edge", slow_synth)
    clip = tts.prefetch("hello there")

    assert clip.ready(0.05) is False      # returned immediately, still rendering
    gate.set()
    assert clip.ready(2.0) is True
    assert clip.path == path
    assert clip.engine == "edge-tts"


def test_play_clip_uses_the_prefetched_audio(tmp_path, monkeypatch, capsys):
    path = tmp_path / "clip.mp3"
    path.write_bytes(b"fake mp3")
    played = []
    monkeypatch.setattr(tts, "_synthesize_edge", lambda text: str(path))
    monkeypatch.setattr(tts, "_play_file", lambda p: played.append(p))

    clip = tts.prefetch("hello")
    engine = tts.play_clip(clip)

    assert engine == "edge-tts"
    assert played == [str(path)]
    assert "edge-tts" in capsys.readouterr().out


def test_play_clip_falls_back_to_sapi_when_synthesis_fails(tmp_path, monkeypatch, capsys):
    spoken = []
    monkeypatch.setattr(tts, "_synthesize_edge", lambda text: None)
    monkeypatch.setattr(tts, "_speak_sapi", lambda text: spoken.append(text))

    clip = tts.prefetch("hello")
    engine = tts.play_clip(clip)

    assert engine == "sapi"
    assert spoken == ["hello"]
    assert "sapi-fallback" in capsys.readouterr().out


def test_speak_is_prefetch_plus_play(monkeypatch):
    calls = []
    monkeypatch.setattr(tts, "_synthesize_edge", lambda text: None)
    monkeypatch.setattr(tts, "_speak_sapi", lambda text: calls.append(text))
    assert tts.speak("hi") == "sapi"
    assert calls == ["hi"]
