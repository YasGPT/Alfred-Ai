"""Tests for the listening layer: tuning, calibration, end-reason diagnostics.

No microphone is opened and no audio is played: FakeRecognizer/FakeSource
stand in for speech_recognition's real objects.
"""

import importlib
import json

import pytest
import speech_recognition as sr

import config
import jarvis


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
    # These tests cover the frozen-energy path; VAD has its own suite.
    monkeypatch.setattr(config, "VAD_ENABLED", False)
    jarvis.STT_STATS.update(not_understood=0, no_speech=0, errors=0)
    yield
    jarvis.STT_STATS.update(not_understood=0, no_speech=0, errors=0)


class FakeSource:
    """Mimics sr.Microphone's context-manager protocol."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeRecognizer:
    """Stands in for sr.Recognizer: records calls, raises what the test asks."""

    def __init__(self, energy=800.0, transcript="Hello Sir", listen_exc=None):
        self.pause_threshold = 0.8
        self.non_speaking_duration = 0.5
        self.phrase_threshold = 0.3
        self.dynamic_energy_threshold = True
        self.energy_threshold = energy
        self.operation_timeout = None
        self.transcript = transcript
        self.listen_exc = listen_exc
        self.calibrations = []
        self.listen_calls = []
        self.energy_after_calibration = None

    def adjust_for_ambient_noise(self, source, duration=1.0):
        self.calibrations.append(duration)
        if self.energy_after_calibration is not None:
            self.energy_threshold = self.energy_after_calibration

    def listen(self, source, timeout=None, phrase_time_limit=None):
        self.listen_calls.append((timeout, phrase_time_limit))
        if self.listen_exc is not None:
            raise self.listen_exc
        return "AUDIO"

    def recognize_google(self, audio, language="en-US"):
        if isinstance(self.transcript, Exception):
            raise self.transcript
        return self.transcript


# ---------- calibration happens once, never inside listen ----------

def test_listen_does_not_calibrate_ambient_noise():
    rec = FakeRecognizer()
    jarvis.listen(rec, FakeSource(), always_on=True)
    assert rec.calibrations == []


def test_recalibrate_calibrates_exactly_once():
    rec = FakeRecognizer()
    jarvis.recalibrate(rec, FakeSource())
    assert len(rec.calibrations) == 1


def test_calibrate_clamps_high_threshold():
    rec = FakeRecognizer()
    rec.energy_after_calibration = 9999.0
    assert jarvis.calibrate(rec, FakeSource()) == config.ENERGY_MAX


def test_calibrate_clamps_low_threshold():
    rec = FakeRecognizer()
    rec.energy_after_calibration = 1.0
    assert jarvis.calibrate(rec, FakeSource()) == config.ENERGY_MIN


# ---------- settings are applied to the recognizer ----------

def test_apply_listen_settings_uses_config_pause_threshold():
    rec = FakeRecognizer()
    jarvis.apply_listen_settings(rec)
    assert rec.pause_threshold == config.PAUSE_THRESHOLD


def test_apply_listen_settings_disables_dynamic_energy(monkeypatch):
    monkeypatch.setattr(config, "DYNAMIC_ENERGY", False)
    rec = FakeRecognizer()
    jarvis.apply_listen_settings(rec)
    assert rec.dynamic_energy_threshold is False


def test_apply_listen_settings_clamps_energy_when_frozen(monkeypatch):
    monkeypatch.setattr(config, "DYNAMIC_ENERGY", False)
    rec = FakeRecognizer(energy=9999.0)
    jarvis.apply_listen_settings(rec)
    assert rec.energy_threshold == config.ENERGY_MAX


def test_pause_threshold_defaults_to_1_1(monkeypatch):
    # Reload config with .env loading stubbed out to prove the code default.
    import dotenv

    original = dotenv.load_dotenv
    monkeypatch.delenv("PAUSE_THRESHOLD", raising=False)
    dotenv.load_dotenv = lambda *a, **k: None
    try:
        importlib.reload(config)
        assert config.PAUSE_THRESHOLD == 1.1
    finally:
        dotenv.load_dotenv = original
        importlib.reload(config)


# ---------- one diagnostic line per listen, with the end reason ----------

def test_one_summary_line_with_params_and_reason(capsys):
    rec = FakeRecognizer()
    jarvis.listen(rec, FakeSource(), always_on=True, timeout=7, phrase_limit=12)
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("[listen]")]
    assert len(lines) == 1
    line = lines[0]
    for fragment in (
        "pause=0.80s",
        "phrase_limit=12.0s",
        "timeout=7.0s",
        "non_speaking=0.50s",
        "dyn_energy=True",
        "energy=800",
        "-> heard",
    ):
        assert fragment in line


def test_phrase_limit_defaults_to_config():
    rec = FakeRecognizer()
    jarvis.listen(rec, FakeSource(), always_on=True)
    assert rec.listen_calls[0][1] == config.PHRASE_TIME_LIMIT


def test_heard_reason_and_lowercased_text():
    rec = FakeRecognizer(transcript="Hey Alfred OPEN NOTEPAD")
    result = jarvis.listen(rec, FakeSource(), always_on=True)
    assert result.reason == "heard"
    assert result.text == "hey alfred open notepad"


def test_not_understood_reason_reported():
    rec = FakeRecognizer(transcript=sr.UnknownValueError())
    result = jarvis.listen(rec, FakeSource(), always_on=True)
    assert result.text is None
    assert result.reason == "not_understood"
    assert jarvis.STT_STATS["not_understood"] == 1


def test_timeout_reason_reported():
    rec = FakeRecognizer(listen_exc=sr.WaitTimeoutError())
    result = jarvis.listen(rec, FakeSource(), always_on=True)
    assert result.text is None
    assert result.reason == "timeout_no_speech"
    assert jarvis.STT_STATS["no_speech"] == 1


def test_stt_error_reason_and_spoken_notice(monkeypatch):
    spoken = []
    monkeypatch.setattr(jarvis, "speak", spoken.append)
    rec = FakeRecognizer(transcript=sr.RequestError("network down"))
    result = jarvis.listen(rec, FakeSource(), always_on=True)
    assert result.reason == "stt_error"
    assert jarvis.STT_STATS["errors"] == 1
    assert len(spoken) == 1
    assert "network" in spoken[0]


def test_empty_transcript_reason():
    rec = FakeRecognizer(transcript="   ")
    result = jarvis.listen(rec, FakeSource(), always_on=True)
    assert result.text is None
    assert result.reason == "empty_transcript"


# ---------- one record per listen in command_log.jsonl ----------

def log_entries():
    with open(jarvis.LOG_FILE, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def test_a_listen_writes_one_record_without_the_transcript():
    rec = FakeRecognizer(transcript="open my bank statement")
    jarvis.listen(rec, FakeSource(), always_on=True, timeout=7, phrase_limit=12)

    entries = log_entries()
    assert len(entries) == 1
    entry = entries[0]
    assert entry["action"] == "listen"
    assert entry["result"] == "heard"
    assert entry["engine"] == "energy"
    assert entry["ended"] == "energy_pause(0.80s)"
    # A stand-in listen takes no real time; the field is still measured.
    assert entry["listen_s"] is not None and 0 <= entry["listen_s"] < 1
    assert entry["stt_s"] is not None
    # The energy fallback cannot say when speech started...
    assert entry["speech_s"] is None
    # ...and nothing that was said reaches the log.
    assert entry["heard"] == ""
    assert "bank" not in json.dumps(entry)


def test_a_listen_that_heard_nothing_still_leaves_a_record():
    rec = FakeRecognizer(transcript=sr.UnknownValueError())
    jarvis.listen(rec, FakeSource(), always_on=True)

    entries = log_entries()
    assert [e["action"] for e in entries] == ["stt_not_understood", "listen"]
    assert entries[-1]["result"] == "not_understood"
    assert entries[-1]["stt_s"] is None
