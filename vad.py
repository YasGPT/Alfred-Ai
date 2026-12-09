"""End-of-phrase detection from voice activity, not from loudness.

`speech_recognition`'s `listen()` ends a phrase when the microphone's RMS energy
stays below `energy_threshold` for `pause_threshold` seconds. That threshold is
calibrated once at startup. If the room's noise floor sits above it, every frame
reads as speech, the pause is never seen, and the listen runs to the phrase
limit -- 30 s inside a session. `command_log.jsonl` shows exactly that: listens
that transcribed nothing, 32-34 s apart.

webrtcvad classifies each 30 ms frame from its spectral shape, so how loud the
room is does not move the end of the phrase. This module turns that per-frame
verdict into a phrase: speech starts after 90 ms of voiced audio and ends after
0.7 s with no voiced frame.

Engine choice -- measured on this machine (Windows, CPython 3.12.10, 16 kHz mono):

  webrtcvad-wheels 2.0.14.post1
      Prebuilt cp312 win_amd64 wheel, ~60 KB C extension, ~5 us per frame.
      The original `webrtcvad` 2.0.10 publishes no cp312 wheel (sdist only, so it
      needs MSVC to build). SAPI speech: 77% of frames voiced at aggressiveness
      2, longest unvoiced gap inside a sentence 480 ms. Room noise at +-100 and
      +-500 LSB: 0% voiced.

  silero-vad 6.3
      More accurate on short/noisy speech, but `silero_vad.model` imports torch
      unconditionally: a 127 MB torch wheel on win_amd64/cp312, or hand-writing
      an onnxruntime wrapper around its bundled models, just to answer "is this
      frame voice?".

webrtcvad is chosen because Alfred is a small always-on local loop: a 60 KB
extension that starts instantly beats a model stack ~2000x its size for this
decision. Swapping engines later means providing the same one-method contract
(`is_speech(frame, rate)`); nothing else here is engine-specific.
"""

from __future__ import annotations

import array
import math
import time
from collections import deque
from typing import Callable, NamedTuple

import speech_recognition as sr

FRAME_MS = 30
FRAME_SECONDS = FRAME_MS / 1000
PRE_ROLL = 0.3      # audio kept from before the first voiced frame
MIN_SPEECH = 0.09   # voiced audio needed to call it speech (3 frames)
MIN_RUN = 3         # consecutive voiced frames that may extend a phrase
WARMUP = 0.15       # frames ignored while webrtcvad settles after start
SUPPORTED_RATES = (8000, 16000, 32000, 48000)


def resample_pcm16(data: bytes, in_rate: int, out_rate: int = 16000) -> bytes:
    """Resample 16-bit mono PCM to out_rate for the webrtcvad classifier."""
    if in_rate == out_rate or not data:
        return data
    try:
        import audioop
        resampled, _ = audioop.ratecv(data, 2, 1, in_rate, out_rate, None)
        return resampled
    except Exception:
        pass
    import array
    samples = array.array("h", data)
    num_out = int(len(samples) * out_rate / in_rate)
    out_samples = array.array("h", [0] * num_out)
    step = in_rate / out_rate
    for i in range(num_out):
        idx = int(i * step)
        if idx < len(samples):
            out_samples[i] = samples[idx]
    return out_samples.tobytes()


class Unavailable(RuntimeError):

    """No usable VAD engine here; the caller should fall back to energy."""


class Capture(NamedTuple):
    """One recorded phrase, with where the speech was inside it."""

    audio: sr.AudioData
    speech_start: float | None   # seconds from the start of the listen
    speech_end: float | None
    end_reason: str              # speech_pause | phrase_limit | stream_end
    elapsed: float               # seconds spent recording
    engine: str                  # webrtcvad | energy


def classifier(aggressiveness: int = 2) -> Callable[[bytes, int], bool]:
    """Return webrtcvad's frame classifier, or raise Unavailable."""
    try:
        import webrtcvad
    except Exception as exc:  # not installed, or no DLL for this Python
        raise Unavailable(f"webrtcvad unavailable ({exc})") from exc
    try:
        engine = webrtcvad.Vad(int(aggressiveness))
    except Exception as exc:
        raise Unavailable(f"webrtcvad rejected aggressiveness {aggressiveness}: {exc}") from exc
    return engine.is_speech


class Endpointer:
    """Frame-by-frame state machine: waiting -> speaking -> done.

    Only `voiced` flags go in, never audio, so this is testable without a
    microphone and behaves the same for every engine.
    """

    def __init__(self, hangover: float = 0.7, min_speech: float = MIN_SPEECH,
                 min_run: int = MIN_RUN, frame: float = FRAME_SECONDS):
        self.hangover = hangover
        self.min_speech = min_speech
        self.min_run = min_run
        self.frame = frame
        self.state = "waiting"
        self.speech_start: float | None = None
        self.speech_end: float | None = None
        self._onset: float | None = None
        self._run = 0

    def feed(self, voiced: bool, now: float) -> str | None:
        """Feed one frame that ended at `now`. Returns 'start', 'end' or None."""
        if self.state == "done":
            return None

        if self.state == "waiting":
            if not voiced:
                self._onset, self._run = None, 0
                return None
            self._run += 1
            if self._onset is None:
                self._onset = now - self.frame
            if now - self._onset >= self.min_speech - 1e-9:
                self.state = "speaking"
                self.speech_start = self._onset
                self.speech_end = now
                return "start"
            return None

        # Speaking. Only a run of voiced frames may extend the phrase, so a
        # single blip of room noise can't hold it open forever.
        if voiced:
            self._run += 1
            if self._run >= self.min_run:
                self.speech_end = now
        else:
            self._run = 0
            if now - self.speech_end >= self.hangover - 1e-9:
                self.state = "done"
                return "end"
        return None


def _frame_rms(frame: bytes) -> float:
    """Compute RMS amplitude of a 16-bit signed mono PCM frame."""
    if not frame:
        return 0.0
    usable = len(frame) - (len(frame) % 2)
    if usable <= 0:
        return 0.0
    samples = array.array("h", frame[:usable])
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


def capture(source, *, timeout: float, phrase_limit: float,
            hangover: float = 0.7, aggressiveness: int = 2,
            min_rms: float = 0.0, extend_min_run: int = MIN_RUN,
            clock: Callable[[], float] = time.monotonic,
            make_classifier: Callable[[int], Callable[[bytes, int], bool]] | None = None,
            should_stop: Callable[[], bool] | None = None,
            ) -> Capture:
    """Record one phrase, ending `hangover` seconds after speech stops.

    Reads the microphone stream directly so that webrtcvad (optionally gated by
    `min_rms` so steady room/fan hiss doesn't hold the mic open forever) decides
    where speech ends. Raises sr.WaitTimeoutError when no voice arrives within
    `timeout`, and Unavailable if the engine can't run.
    """
    rate = int(getattr(source, "SAMPLE_RATE", 16000))
    width = int(getattr(source, "SAMPLE_WIDTH", 2))
    if rate not in SUPPORTED_RATES or width != 2:
        raise Unavailable(f"webrtcvad needs 16-bit 8/16/32/48 kHz audio, "
                          f"not {rate} Hz / {width} bytes")

    frame_samples = rate * FRAME_MS // 1000
    expected_bytes = frame_samples * width

    is_speech = (make_classifier or classifier)(aggressiveness)
    started = clock()
    endpointer = Endpointer(hangover=hangover, min_run=extend_min_run, frame=FRAME_MS / 1000)
    pre_roll: deque[bytes] = deque(maxlen=max(1, round(PRE_ROLL * 1000 / FRAME_MS)))
    frames: list[bytes] = []
    reason = "stream_end"

    with source:
        stream = source.stream
        # PyAudio MicrophoneStream.read expects sample count; FakeStream takes either
        read_units = frame_samples if hasattr(source, "format") else expected_bytes
        while True:
            if should_stop is not None and should_stop():
                reason = "cancelled"
                break
            now = clock() - started
            if endpointer.state == "waiting" and now >= timeout:
                raise sr.WaitTimeoutError(f"no speech within {timeout:.1f}s")
            if now >= phrase_limit:
                reason = "phrase_limit"
                break

            try:
                frame = stream.read(read_units, exception_on_overflow=False)
            except TypeError:
                frame = stream.read(read_units)

            if len(frame) < expected_bytes:
                reason = "stream_end"
                break
            frame = frame[:expected_bytes]

            at = now + FRAME_MS / 1000

            # The first frames after opening the stream sometimes read as voice
            # whatever the input is, so the engine is fed them (it needs the
            # history) but its verdict is not believed until the warm-up ends.
            verdict = bool(is_speech(frame, rate))
            if verdict and min_rms > 0.0 and _frame_rms(frame) < min_rms:
                verdict = False
            voiced = verdict if at > WARMUP else False
            event = endpointer.feed(voiced, at)



            if endpointer.state == "waiting":
                pre_roll.append(frame)
            elif endpointer.state == "speaking":
                if pre_roll:
                    frames.extend(pre_roll)
                    pre_roll.clear()
                frames.append(frame)

            if event == "end":
                reason = "speech_pause"
                break

    return Capture(
        audio=sr.AudioData(b"".join(frames), rate, width),
        speech_start=endpointer.speech_start,
        speech_end=endpointer.speech_end,
        end_reason=reason,
        elapsed=clock() - started,
        engine="webrtcvad",
    )


class MeterResult(NamedTuple):
    """What the VAD made of one measuring window."""

    seconds: float   # wall time measured
    frames: int      # 30ms frames counted (warm-up excluded)
    voiced: int      # of those, the ones called voice

    @property
    def percent(self) -> float:
        return 0.0 if not self.frames else 100.0 * self.voiced / self.frames


def meter(source, *, seconds: float = 10.0, aggressiveness: int = 2,
          clock: Callable[[], float] = time.monotonic,
          make_classifier: Callable[[int], Callable[[bytes, int], bool]] | None = None,
          on_second: Callable[[int, int, int], None] | None = None,
          ) -> MeterResult:
    """Measure what share of the microphone's frames the VAD calls voice.

    A quiet room reads near 0%; talking pushes it up. No energy threshold is
    involved, so this is the room exactly as the end-of-phrase detector sees it.
    `on_second(second, voiced, frames)` runs after each whole second, so the
    number can be watched while it moves. Warm-up frames are fed to the engine
    but not counted: webrtcvad's first verdicts after a stream opens read as
    voice whatever the input is.
    """
    rate = int(getattr(source, "SAMPLE_RATE", 16000))
    width = int(getattr(source, "SAMPLE_WIDTH", 2))
    if rate not in SUPPORTED_RATES or width != 2:
        raise Unavailable(f"webrtcvad needs 16-bit 8/16/32/48 kHz audio, "
                          f"not {rate} Hz / {width} bytes")

    frame_samples = rate * FRAME_MS // 1000
    expected_bytes = frame_samples * width

    is_speech = (make_classifier or classifier)(aggressiveness)
    started = clock()
    frames = voiced = 0
    bucket = 0
    bucket_frames = bucket_voiced = 0

    with source:
        stream = source.stream
        read_units = frame_samples if hasattr(source, "format") else expected_bytes
        while True:
            now = clock() - started
            if now >= seconds:
                break
            try:
                frame = stream.read(read_units, exception_on_overflow=False)
            except TypeError:
                frame = stream.read(read_units)

            if len(frame) < expected_bytes:
                break
            frame = frame[:expected_bytes]
            at = now + FRAME_MS / 1000

            verdict = bool(is_speech(frame, rate))
            if at <= WARMUP:
                continue


            frames += 1
            bucket_frames += 1
            if verdict:
                voiced += 1
                bucket_voiced += 1
            while at >= bucket + 1:
                bucket += 1
                if on_second is not None:
                    on_second(bucket, bucket_voiced, bucket_frames)
                bucket_frames = bucket_voiced = 0

    return MeterResult(seconds=clock() - started, frames=frames, voiced=voiced)
