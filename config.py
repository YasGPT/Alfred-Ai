"""Central configuration — single source of truth for the assistant."""

import os

from dotenv import load_dotenv

load_dotenv()

ASSISTANT_NAME = os.getenv("ASSISTANT_NAME", "Alfred")
ASSISTANT_NICKNAME = os.getenv("ASSISTANT_NICKNAME", "Alfie")

# Wake phrase = greeting word + name variant (fuzzy matched).
GREETINGS = [
    g.strip().lower()
    for g in os.getenv("GREETINGS", "hey,hi,hello,okay,ok,yo").split(",")
    if g.strip()
]
NAME_VARIANTS = [
    v.strip().lower()
    for v in os.getenv(
        "NAME_VARIANTS", "alfred,alfie,elfred,alfrid,alford,alfredo"
    ).split(",")
    if v.strip()
]
WAKE_THRESHOLD = float(os.getenv("WAKE_THRESHOLD", "0.8"))

# Active-session window after the wake phrase (seconds).
SESSION_TIMEOUT = int(os.getenv("SESSION_TIMEOUT", "60"))

# Microphone: None = system default, or integer device index.
_mic = os.getenv("MIC_INDEX", "").strip()
MIC_INDEX = int(_mic) if _mic else None

# TTS
JARVIS_VOICE = os.getenv("JARVIS_VOICE", "en-GB-RyanNeural")
JARVIS_RATE = os.getenv("JARVIS_RATE", "+0%")
JARVIS_PITCH = os.getenv("JARVIS_PITCH", "+0Hz")
