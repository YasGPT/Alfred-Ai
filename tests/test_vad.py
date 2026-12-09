"""Tests for the VAD end-of-phrase detector.

No microphone is opened and no audio is played: frames and the classifier are
scripted, and time is a fake clock.
"""

import importlib
import json
import re
import sys

import pytest
import speech_recognition as sr

import config
import jarvis
import vad

SILENT = b"\x00" * 960
VOICED = b"\x01" * 960
F = vad.FRAME_SECONDS


def is_voice(frame, rate):
    return frame[:1] == b"\x01"


def feed(endpointer, flags):
    """Feed one flag per 30ms frame; returns [(event, time)]."""
    events, now = [], 0.0
    for flag in flags:
        now += F
        event = endpointer.feed(flag, now)
        if event:
            events.append((event, now))
    return events


# ---------- when the phrase ends ----------

def test_phrase_ends_about_0_7s_after_speech_stops():
    endpointer = vad.Endpointer(hangover=0.7)
    events = feed(endpointer, [False] * 3 + [True] * 10 + [False] * 40)

    assert [e for e, _ in events] == ["start", "end"]
    silence_after_speech = events[1][1] - endpointer.speech_end
    assert 0.70 <= silence_after_speech <= 0.75


def test_a_breath_shorter_than_the_hangover_does_not_end_the_phrase():
    endpointer = vad.Endpointer(hangover=0.7)
    # 20 silent frames = 0.60s, just under the 0.7s hangover.
    events = feed(endpointer, [True] * 10 + [False] * 20 + [True] * 10 + [False] * 40)

    assert [e for e, _ in events] == ["start", "end"]
    assert events[-1][1] > 1.5          # ended after the second run, not the first


def test_a_single_voiced_blip_does_not_hold_the_phrase_open():
    without = vad.Endpointer()
    end_without = feed(without, [True] * 10 + [False] * 40)[-1][1]

    with_blip = vad.Endpointer()
    end_with_blip = feed(
        with_blip, [True] * 10 + [False] * 20 + [True] + [False] * 40
    )[-1][1]

    assert end_with_blip == pytest.approx(end_without, abs=F)


def test_speech_start_is_the_onset_not_the_listen_start():
    endpointer = vad.Endpointer()
    feed(endpointer, [False] * 30 + [True] * 5 + [False] * 30)
    assert endpointer.speech_start == pytest.approx(0.90, abs=F)


def test_a_click_shorter_than_min_speech_never_starts_a_phrase():
    endpointer = vad.Endpointer()
    assert feed(endpointer, [False] * 3 + [True] * 2 + [False] * 30) == []


def test_nothing_happens_after_the_phrase_has_ended():
    endpointer = vad.Endpointer()
    feed(endpointer, [True] * 10 + [False] * 40)
    assert endpointer.state == "done"
    assert endpointer.feed(True, 10.0) is None
    assert endpointer.feed(False, 20.0) is None


# ---------- recording one phrase ----------

class FakeStream:
    def __init__(self, frames):
        self.frames = list(frames)
        self.reads = 0

    def read(self, num_frames, exception_on_overflow=False):
        self.reads += 1
        return self.frames.pop(0) if self.frames else b""


class FakeSource:
    SAMPLE_RATE = 16000
    SAMPLE_WIDTH = 2

    def __init__(self, frames):
        self.stream = FakeStream(frames)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Clock:
    """One frame of scripted time passes per call."""

    def __init__(self, step=F):
        self.now = 0.0
        self.step = step

    def __call__(self):
        self.now += self.step
        return self.now


def record(frames, timeout=5.0, phrase_limit=10.0, classify=None, **kwargs):
    return vad.capture(
        FakeSource(frames), timeout=timeout, phrase_limit=phrase_limit,
        clock=Clock(), make_classifier=lambda _a: (classify or is_voice), **kwargs
    )


def test_capture_reports_both_ends_and_why_it_stopped():
    capture = record([SILENT] * 10 + [VOICED] * 20 + [SILENT] * 40)

    assert capture.engine == "webrtcvad"
    assert capture.end_reason == "speech_pause"
    assert capture.speech_start == pytest.approx(0.30, abs=0.04)
    assert capture.speech_end - capture.speech_start == pytest.approx(0.60, abs=0.05)
    # Pre-roll plus the voiced frames plus the 0.7s tail, all handed to the
    # recogniser -- no first syllable lost, no cut-off last word.
    assert len(capture.audio.get_raw_data()) > 40 * 960
    assert (capture.audio.sample_rate, capture.audio.sample_width) == (16000, 2)


def test_capture_raises_wait_timeout_when_nobody_speaks():
    with pytest.raises(sr.WaitTimeoutError):
        record([SILENT] * 400, timeout=2.0, phrase_limit=10.0)


def test_capture_stops_at_the_phrase_limit_when_speech_never_ends():
    capture = record([VOICED] * 400, timeout=1.0, phrase_limit=2.0)
    assert capture.end_reason == "phrase_limit"


def test_capture_ignores_vad_cold_start_false_positives():
    # A noisy input reads as voice for the first frames of every stream; that
    # must not count as somebody speaking.
    calls = {"n": 0}

    def cold_start(frame, rate):
        calls["n"] += 1
        return calls["n"] <= 4

    with pytest.raises(sr.WaitTimeoutError):
        record([SILENT] * 200, timeout=1.0, phrase_limit=3.0, classify=cold_start)


def test_capture_min_rms_and_extend_min_run_prevent_noise_hangs():
    import struct
    low_noise = struct.pack("<" + "h" * 480, *([120] * 480))
    loud_voice = struct.pack("<" + "h" * 480, *([1800] * 480))
    # Classifier falsely marks EVERY frame voiced; min_rms blocks low_noise after speech ends.
    frames = [low_noise] * 10 + [loud_voice] * 25 + [low_noise] * 80
    cap = vad.capture(
        FakeSource(frames),
        timeout=5.0,
        phrase_limit=20.0,
        hangover=1.4,
        min_rms=320.0,
        extend_min_run=5,
        clock=Clock(),
        make_classifier=lambda _a: (lambda frame, rate: True),
    )
    assert cap.end_reason == "speech_pause"
    assert cap.elapsed < 3.0


def test_capture_refuses_a_sample_rate_webrtcvad_cannot_use():
    class OddRate(FakeSource):
        SAMPLE_RATE = 44100

    with pytest.raises(vad.Unavailable):
        vad.capture(OddRate([SILENT] * 10), timeout=1, phrase_limit=1,
                    clock=Clock(), make_classifier=lambda _a: is_voice)


def test_classifier_says_unavailable_when_webrtcvad_is_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "webrtcvad", None)
    with pytest.raises(vad.Unavailable):
        vad.classifier(2)


# ---------- the listen line Alfred prints ----------

class FakeRecognizer:
    def __init__(self, transcript="hello sir"):
        self.pause_threshold = 1.1
        self.non_speaking_duration = 0.5
        self.dynamic_energy_threshold = False
        self.energy_threshold = 800.0
        self.transcript = transcript
        self.listen_calls = []

    def listen(self, source, timeout=None, phrase_time_limit=None):
        self.listen_calls.append((timeout, phrase_time_limit))
        return sr.AudioData(b"\x00" * 3200, 16000, 2)

    def recognize_google(self, audio, language="en-US"):
        return self.transcript


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(config, "VAD_ENABLED", True)
    jarvis.STT_STATS.update(not_understood=0, no_speech=0, errors=0)
    yield
    jarvis.STT_STATS.update(not_understood=0, no_speech=0, errors=0)


def listen_lines(capsys):
    return [l for l in capsys.readouterr().out.splitlines()
            if l.startswith("[listen]")]


def test_listen_prints_one_line_with_speech_start_end_and_reason(monkeypatch, capsys):
    monkeypatch.setattr(jarvis.vad, "classifier", lambda aggressiveness=2: is_voice)

    real_capture = vad.capture

    def scripted_clock(source, **options):
        # A scripted stream delivers every frame instantly; clock it by frame.
        return real_capture(source, clock=Clock(), **options)

    monkeypatch.setattr(jarvis.vad, "capture", scripted_clock)

    result = jarvis.listen(
        FakeRecognizer(), FakeSource([SILENT] * 10 + [VOICED] * 20 + [SILENT] * 40),
        always_on=True, timeout=5, phrase_limit=10,
    )

    assert result.reason == "heard"
    lines = listen_lines(capsys)
    assert len(lines) == 1
    line = lines[0]
    assert "engine=webrtcvad" in line
    assert "ended=speech_pause" in line
    assert "listen=" in line
    assert re.search(r"speech=\d\d:\d\d:\d\d\.\d\d\d->\d\d:\d\d:\d\d\.\d\d\d "
                     r"\(\d\.\d\ds\)", line)
    assert "-> heard" in line


def test_listen_falls_back_to_the_energy_method_when_vad_cannot_run(monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise vad.Unavailable("no webrtcvad here")

    monkeypatch.setattr(jarvis.vad, "capture", boom)
    recognizer = FakeRecognizer()

    result = jarvis.listen(recognizer, FakeSource([]), always_on=True,
                           timeout=5, phrase_limit=10)

    assert result.reason == "heard"
    assert recognizer.listen_calls == [(5, 10)]
    out = capsys.readouterr().out
    assert "VAD unavailable" in out
    line = [l for l in out.splitlines()
            if l.startswith("[listen]") and "-> heard" in l][0]
    assert "engine=energy" in line
    assert "ended=energy_pause(1.10s)" in line
    assert "speech=n/a" in line


def test_a_window_with_no_voiced_frame_is_reported_as_no_speech(monkeypatch, capsys):
    monkeypatch.setattr(jarvis.vad, "classifier", lambda aggressiveness=2: is_voice)
    recognizer = FakeRecognizer()

    # Phrase limit reached before the no-speech timeout, with empty audio.
    result = jarvis.listen(recognizer, FakeSource([SILENT] * 200), always_on=True,
                           timeout=5.0, phrase_limit=1.0)

    assert result.reason == "timeout_no_speech"
    assert jarvis.STT_STATS["no_speech"] == 1


# ---------- measuring the room (--mic-meter) ----------

def measure(frames, seconds=3.0, classify=None, on_second=None):
    return vad.meter(FakeSource(frames), seconds=seconds, clock=Clock(),
                     make_classifier=lambda _a: (classify or is_voice),
                     on_second=on_second)


def test_meter_reads_zero_percent_in_a_silent_room():
    result = measure([SILENT] * 400)
    assert result.frames > 60
    assert result.voiced == 0
    assert result.percent == 0.0


def test_meter_rises_when_half_the_frames_are_voice():
    # Every other frame voiced for the whole window: about half the share.
    result = measure([SILENT, VOICED] * 200)
    assert 40.0 <= result.percent <= 60.0


def test_meter_does_not_count_the_vad_cold_start():
    calls = {"n": 0}

    def cold_start(frame, rate):
        calls["n"] += 1
        return calls["n"] <= 4

    result = measure([SILENT] * 400, classify=cold_start)
    assert result.voiced == 0     # four 30ms frames = 0.12s, inside the warm-up


def test_meter_reports_each_second_as_it_passes():
    rows = []
    measure([VOICED] * 400, seconds=2.0,
            on_second=lambda s, v, f: rows.append((s, v, f)))
    assert [s for s, _, _ in rows] == [1, 2]
    assert all(v == f for _, v, f in rows)    # every frame scripted as voice


def test_meter_stops_at_the_requested_time():
    result = measure([SILENT] * 400, seconds=2.0)
    assert result.seconds <= 2.1
    assert result.frames < 70                 # ~66 frames of 30ms


def test_mic_meter_prints_a_share_per_second_and_a_total(monkeypatch, capsys):
    monkeypatch.setattr(jarvis, "_mic_label", lambda index: "test mic")
    real_meter = vad.meter

    def scripted(source, **options):
        return real_meter(source, clock=Clock(), **options)

    monkeypatch.setattr(jarvis.vad, "meter", scripted)
    monkeypatch.setattr(
        jarvis, "make_source",
        lambda: FakeSource([SILENT] * 10 + [VOICED] * 20 + [SILENT] * 400),
    )

    assert jarvis._mic_meter(3.0) == 0
    out = capsys.readouterr().out
    assert "[mic-meter] t= 1s" in out
    assert "total voiced=" in out


def test_mic_meter_reports_an_unavailable_vad(monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise vad.Unavailable("no webrtcvad here")

    monkeypatch.setattr(jarvis, "_mic_label", lambda index: "test mic")
    monkeypatch.setattr(jarvis.vad, "meter", boom)
    monkeypatch.setattr(jarvis, "make_source", lambda: FakeSource([]))

    assert jarvis._mic_meter(3.0) == 1
    assert "no webrtcvad here" in capsys.readouterr().out


def test_mic_meter_takes_an_optional_duration():
    argv = ["jarvis.py", "--mic-meter"]
    assert jarvis._mic_meter_seconds(argv) == 10.0
    assert jarvis._mic_meter_seconds(argv + ["4"]) == 4.0
    assert jarvis._mic_meter_seconds(argv + ["999"]) == 60.0


# ---------- the record each listen leaves in command_log.jsonl ----------

def test_each_vad_listen_logs_speech_length_and_end_reason(monkeypatch, capsys):
    monkeypatch.setattr(jarvis.vad, "classifier", lambda aggressiveness=2: is_voice)
    real_capture = vad.capture

    def scripted_clock(source, **options):
        return real_capture(source, clock=Clock(), **options)

    monkeypatch.setattr(jarvis.vad, "capture", scripted_clock)

    jarvis.listen(FakeRecognizer(transcript="hello sir"),
                  FakeSource([SILENT] * 10 + [VOICED] * 20 + [SILENT] * 40),
                  always_on=True, timeout=5, phrase_limit=10)

    with open(jarvis.LOG_FILE, encoding="utf-8") as f:
        entries = [json.loads(line) for line in f if line.strip()]
    assert len(entries) == 1
    entry = entries[0]
    assert entry["action"] == "listen"
    assert entry["engine"] == "webrtcvad"
    assert entry["ended"] == "speech_pause"
    assert entry["speech_s"] == pytest.approx(0.60, abs=0.05)
    assert entry["listen_s"] > entry["speech_s"]
    assert entry["stt_s"] is not None
    assert entry["heard"] == ""
    assert "hello" not in json.dumps(entry)


# ---------- defaults ----------

def test_make_source_requests_16000_hz(monkeypatch):
    recorded = []

    class FakeMic:
        def __init__(self, device_index=None, sample_rate=None):
            recorded.append((device_index, sample_rate))
            self.SAMPLE_RATE = sample_rate or 16000
            self.SAMPLE_WIDTH = 2

    monkeypatch.setattr(jarvis.sr, "Microphone", FakeMic)
    mic = jarvis.make_source()
    assert recorded[0][1] == 16000
    assert mic.SAMPLE_RATE == 16000


def test_check_vad_status():
    class MockSource:
        SAMPLE_RATE = 16000
        SAMPLE_WIDTH = 2

    status = jarvis.check_vad_status(MockSource())
    assert "VAD ready: 16000 Hz" in status

    class Mock44100Source:
        SAMPLE_RATE = 44100
        SAMPLE_WIDTH = 2

    status_44k = jarvis.check_vad_status(Mock44100Source())
    assert "44100" in status_44k



def test_vad_defaults_are_on_with_a_0_7s_hangover(monkeypatch):

    import dotenv

    original = dotenv.load_dotenv
    monkeypatch.delenv("VAD_ENABLED", raising=False)
    monkeypatch.delenv("VAD_HANGOVER", raising=False)
    dotenv.load_dotenv = lambda *a, **k: None
    try:
        importlib.reload(config)
        assert config.VAD_ENABLED is True
        assert config.VAD_HANGOVER == 0.7
        assert config.VAD_AGGRESSIVENESS == 2
    finally:
        dotenv.load_dotenv = original
        importlib.reload(config)
