"""Text-to-speech for JARVIS.

Primary: edge-tts neural voices (free, no API key) played through pygame.
Fallback: pyttsx3 (Windows SAPI) if edge-tts or pygame fails.
"""

import asyncio
import os
import tempfile

from config import ASSISTANT_NAME, JARVIS_PITCH, JARVIS_RATE, JARVIS_VOICE

VOICE = JARVIS_VOICE
RATE = JARVIS_RATE
PITCH = JARVIS_PITCH

_engine = None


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


def _speak_edge(text: str) -> None:
    """Generate mp3 via edge-tts and play it with pygame."""
    import edge_tts
    import pygame

    fd, path = tempfile.mkstemp(suffix=".mp3")
    os.close(fd)
    try:
        communicate = edge_tts.Communicate(text, VOICE, rate=RATE, pitch=PITCH)
        asyncio.run(communicate.save(path))

        if not pygame.mixer.get_init():
            pygame.mixer.init()
        pygame.mixer.music.load(path)
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            pygame.time.wait(100)
        pygame.mixer.music.unload()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def speak(text: str) -> None:
    """Speak text aloud; falls back to SAPI if the neural voice fails."""
    print(f"{ASSISTANT_NAME}: {text}")
    try:
        _speak_edge(text)
    except Exception:
        _speak_sapi(text)


def warmup() -> None:
    """Initialize pygame mixer ahead of first use."""
    try:
        import pygame
        if not pygame.mixer.get_init():
            pygame.mixer.init()
    except Exception:
        pass
