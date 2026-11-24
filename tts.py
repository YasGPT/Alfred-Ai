"""Text-to-speech for Alfred.

Primary: edge-tts neural voices (free, no API key) played through pygame.
Fallback: pyttsx3 (Windows SAPI) — ONLY if edge-tts fails before any
audio is played. Once playback has started we never double-speak.
"""

import asyncio
import os
import tempfile

from config import ASSISTANT_NAME, JARVIS_PITCH, JARVIS_RATE, JARVIS_VOICE

VOICE = JARVIS_VOICE
RATE = JARVIS_RATE
PITCH = JARVIS_PITCH

# Language switching: "speak tamil" / "speak english" updates these.
CURRENT_VOICE = VOICE
CURRENT_RATE = RATE
CURRENT_PITCH = PITCH

_engine = None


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


def _speak_edge(text: str) -> bool:
    """Generate mp3 via edge-tts and play it with pygame.

    Returns True if playback started, False if generation failed early.
    Raises nothing after playback begins — post-play errors are swallowed
    so the SAPI fallback can never double-speak.
    """
    import edge_tts
    import pygame

    fd, path = tempfile.mkstemp(suffix=".mp3")
    os.close(fd)
    try:
        communicate = edge_tts.Communicate(
            text, CURRENT_VOICE, rate=CURRENT_RATE, pitch=CURRENT_PITCH
        )
        asyncio.run(communicate.save(path))

        if not pygame.mixer.get_init():
            pygame.mixer.init()
        pygame.mixer.music.load(path)
        pygame.mixer.music.play()

        # Playback has begun — from here on, never fall back.
        try:
            while pygame.mixer.music.get_busy():
                pygame.time.wait(100)
            pygame.mixer.music.unload()
        except Exception:
            pass
        return True
    except Exception:
        return False
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def speak(text: str) -> str:
    """Speak text aloud. Returns the engine used ('edge-tts' or 'sapi')."""
    print(f"{ASSISTANT_NAME} [{CURRENT_VOICE}]: {text}")
    if _speak_edge(text):
        print(f"[tts: edge-tts/{CURRENT_VOICE}]")
        return "edge-tts"
    _speak_sapi(text)
    print("[tts: sapi-fallback]")
    return "sapi"


def warmup() -> None:
    """Initialize pygame mixer ahead of first use."""
    try:
        import pygame
        if not pygame.mixer.get_init():
            pygame.mixer.init()
    except Exception:
        pass
