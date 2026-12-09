"""Text-to-speech for Alfred.

Primary: edge-tts neural voices (free, no API key) played through pygame.
Fallback: pyttsx3 (Windows SAPI) — ONLY if edge-tts synthesis fails, which
is decided before any audio for that sentence is played, so we never
double-speak.

`prefetch()` renders a sentence in the background; `play_clip()` plays it.
Callers start rendering sentence N+1 before sentence N finishes playing, so
the download of the next clip overlaps the current playback.
"""

import asyncio
import os
import tempfile
import threading

from config import ASSISTANT_NAME, JARVIS_PITCH, JARVIS_RATE, JARVIS_VOICE

VOICE = JARVIS_VOICE
RATE = JARVIS_RATE
PITCH = JARVIS_PITCH

# Language switching: "speak tamil" / "speak english" updates these.
CURRENT_VOICE = VOICE
CURRENT_RATE = RATE
CURRENT_PITCH = PITCH

_engine = None
_STOP_EVENT = threading.Event()


def stop_speaking() -> None:
    """Immediately stop active playback and cancel queued sentence clips."""
    _STOP_EVENT.set()
    try:
        import pygame
        if pygame.mixer.get_init():
            pygame.mixer.music.stop()
            pygame.mixer.music.unload()
    except Exception:
        pass
    try:
        if _engine is not None:
            _engine.stop()
    except Exception:
        pass


def clear_stop() -> None:
    _STOP_EVENT.clear()


def is_stopped() -> bool:
    return _STOP_EVENT.is_set()


def set_voice(voice: str, rate: str = RATE, pitch: str = PITCH) -> None:
    """Switch the neural voice at runtime (e.g. Tamil <-> English)."""
    global CURRENT_VOICE, CURRENT_RATE, CURRENT_PITCH
    CURRENT_VOICE, CURRENT_RATE, CURRENT_PITCH = voice, rate, pitch


def current_voice() -> str:
    return CURRENT_VOICE


def _sapi_engine():
    global _engine
    if _engine is None:
        import pyttsx3
        _engine = pyttsx3.init()
        _engine.setProperty("rate", 175)
        try:
            for v in _engine.getProperty("voices"):
                if any(k in v.name.lower() for k in ("david", "mark", "guy", "male")):
                    _engine.setProperty("voice", v.id)
                    break
        except Exception:
            pass
    return _engine


def _speak_sapi(text: str) -> None:
    engine = _sapi_engine()
    engine.say(text)
    engine.runAndWait()


def _discard(path: str | None) -> None:
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        pass


def _tts_temp_dir() -> str | None:
    try:
        import config
        if getattr(config, "DATA_DIR", None):
            d = os.path.join(config.DATA_DIR, "tts_tmp")
            os.makedirs(d, exist_ok=True)
            return d
    except Exception:
        pass
    return None


def _synthesize_edge(text: str) -> str | None:
    """Render text to an mp3 with edge-tts. Returns the path, or None on failure.

    Nothing is played here, so a failure can still fall back to SAPI.
    """
    import edge_tts

    fd, path = tempfile.mkstemp(suffix=".mp3", dir=_tts_temp_dir())
    os.close(fd)
    try:
        communicate = edge_tts.Communicate(
            text, CURRENT_VOICE, rate=CURRENT_RATE, pitch=CURRENT_PITCH
        )
        asyncio.run(communicate.save(path))
        return path
    except Exception:
        _discard(path)
        return None


def _play_file(path: str) -> None:
    """Play an mp3 with pygame and block until it finishes.

    Errors after playback starts are swallowed on purpose: the audio for this
    sentence already exists, so falling back now would double-speak.
    """
    import pygame

    try:
        if not pygame.mixer.get_init():
            pygame.mixer.init()
        pygame.mixer.music.load(path)
        pygame.mixer.music.play()
        try:
            while pygame.mixer.music.get_busy():
                if _STOP_EVENT.is_set():
                    pygame.mixer.music.stop()
                    break
                pygame.time.wait(25)
            pygame.mixer.music.unload()
        except Exception:
            pass
    except Exception:
        pass


class Clip:
    """One sentence being rendered in the background, played when asked."""

    def __init__(self, text: str):
        self.text = text
        self.path: str | None = None
        self.engine = "pending"  # pending | edge-tts | sapi
        self._done = threading.Event()
        self._thread: threading.Thread | None = None

    def _render(self) -> None:
        try:
            self.path = _synthesize_edge(self.text)
            self.engine = "edge-tts" if self.path else "sapi"
        except Exception:
            self.path = None
            self.engine = "sapi"
        finally:
            self._done.set()

    def start(self) -> "Clip":
        self._thread = threading.Thread(target=self._render, daemon=True)
        self._thread.start()
        return self

    def ready(self, timeout: float | None = None) -> bool:
        """Block until the audio exists (or the timeout expires)."""
        return self._done.wait(timeout)



def prefetch(text: str) -> Clip:
    """Start rendering text to speech now; play it later with play_clip()."""
    return Clip(text).start()


def play_clip(clip: Clip) -> str:
    """Play a prefetched clip (waiting for its audio if still rendering)."""
    if _STOP_EVENT.is_set():
        return "stopped"
    clip.ready()
    if _STOP_EVENT.is_set():
        if clip.path:
            _discard(clip.path)
        return "stopped"
    print(f"{ASSISTANT_NAME} [{CURRENT_VOICE}]: {clip.text}")
    if clip.engine == "edge-tts" and clip.path:
        _play_file(clip.path)
        _discard(clip.path)
        print(f"[tts: edge-tts/{CURRENT_VOICE}]")
        return "edge-tts"
    _speak_sapi(clip.text)
    print("[tts: sapi-fallback]")
    return "sapi"


def speak(text: str) -> str:
    """Speak text aloud. Returns the engine used ('edge-tts' or 'sapi')."""
    clear_stop()
    return play_clip(prefetch(text))


def warmup() -> None:
    """Initialize pygame mixer ahead of first use."""
    try:
        import pygame
        if not pygame.mixer.get_init():
            pygame.mixer.init()
    except Exception:
        pass
