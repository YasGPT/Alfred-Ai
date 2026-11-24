"""Wake-word detection layer.

Supports (in priority order):
  1. openWakeWord  — free, local. Needs a trained model for the wake phrase.
     Pretrained models do NOT include "Brandon" — see README for training.
  2. Picovoice Porcupine — free tier, custom keywords via Picovoice Console.
     Needs PORCUPINE_ACCESS_KEY in .env.
  3. None — falls back to continuous Google-STT transcription (current behavior).

The detector only decides "wake word heard?" — the actual command is still
transcribed by speech_recognition as before.
"""

import os
import sys
import time

import config

MODELS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")


def _model_path() -> str | None:
    """Look for a trained Brandon model in models/."""
    for f in os.listdir(MODELS_DIR) if os.path.isdir(MODELS_DIR) else []:
        if "brandon" in f.lower() or "bradd" in f.lower():
            return os.path.join(MODELS_DIR, f)
    return None


class OpenWakeWordDetector:
    name = "openwakeword"

    def __init__(self):
        import openwakeword
        from openwakeword.model import Model

        path = _model_path()
        if not path:
            raise FileNotFoundError(
                "No Brandon model found in models/. Train one or drop a "
                ".tflite model there (see README)."
            )
        self.model = Model(wakeword_models=[path], inference_framework="onnx")
        self._frame_size = self.model.predict(
            __import__("numpy").zeros(self.model.settings("target_frames") * 1280, dtype="float32")
        ) if False else None  # placeholder, frame size set in listen loop

    def listen(self, timeout: float = 8.0) -> bool:
        """Block until wake word detected or timeout. Returns True if heard."""
        import numpy as np
        import pyaudio

        RATE = 16000
        FRAME = int(RATE * 0.08)  # 80ms frames, what openWakeWord expects
        p = pyaudio.PyAudio()
        stream = p.open(format=pyaudio.paInt16, channels=1, rate=RATE,
                        input=True, frames_per_buffer=FRAME)
        deadline = time.time() + timeout
        try:
            while time.time() < deadline:
                data = stream.read(FRAME, exception_on_overflow=False)
                audio = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
                preds = self.model.predict(audio)
                if any(v >= 0.5 for v in preds.values()):
                    return True
        finally:
            stream.stop_stream(); stream.close(); p.terminate()
        return False


class PorcupineDetector:
    name = "porcupine"

    def __init__(self):
        import pvporcupine
        key = os.getenv("PORCUPINE_ACCESS_KEY", "")
        if not key:
            raise ValueError("PORCUPINE_ACCESS_KEY not set")
        # Custom keyword must be trained in Picovoice Console first.
        kw_path = os.path.join(MODELS_DIR, "brandon_windows.ppn")
        if not os.path.exists(kw_path):
            raise FileNotFoundError(f"Missing {kw_path} — train keyword in Picovoice Console")
        self._pv = pvporcupine
        self.porcupine = pvporcupine.create(access_key=key, keyword_paths=[kw_path])

    def listen(self, timeout: float = 8.0) -> bool:
        import pyaudio

        p = pyaudio.PyAudio()
        stream = p.open(format=pyaudio.paInt16, channels=1,
                        rate=self.porcupine.sample_rate,
                        input=True, frames_per_buffer=self.porcupine.frame_length)
        deadline = time.time() + timeout
        try:
            while time.time() < deadline:
                data = stream.read(self.porcupine.frame_length, exception_on_overflow=False)
                idx = self.porcupine.process(data)
                if idx >= 0:
                    return True
        finally:
            stream.stop_stream(); stream.close(); p.terminate(); self.porcupine.delete()
        return False


def create_detector():
    """Return a wake-word detector, or None to use continuous-STT fallback."""
    try:
        return OpenWakeWordDetector()
    except Exception as e:
        print(f"[wakeword] openWakeWord unavailable: {e}")
    try:
        return PorcupineDetector()
    except Exception as e:
        print(f"[wakeword] Porcupine unavailable: {e}")
    print("[wakeword] No wake-word engine — falling back to continuous listening.")
    return None


def main_wake_listen(detector, timeout: float = 8.0) -> bool:
    """Convenience wrapper used by jarvis.py."""
    return detector.listen(timeout=timeout)
