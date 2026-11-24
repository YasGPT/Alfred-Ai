"""Central configuration — single source of truth for the assistant."""

import os

from dotenv import load_dotenv

load_dotenv()

ASSISTANT_NAME = os.getenv("ASSISTANT_NAME", "Brandon")
ASSISTANT_NICKNAME = os.getenv("ASSISTANT_NICKNAME", "Bradd")

# Wake words, comma-separated in .env. Defaults target "Brandon"/"Bradd".
WAKE_WORDS = [
    w.strip().lower()
    for w in os.getenv("WAKE_WORDS", "brandon,bradd,hey brandon").split(",")
    if w.strip()
]

# Optional legacy wake words — enable by adding to .env:
#   EXTRA_WAKE_WORDS=jarvis,friday
EXTRA_WAKE_WORDS = [
    w.strip().lower()
    for w in os.getenv("EXTRA_WAKE_WORDS", "").split(",")
    if w.strip()
]

ALL_WAKE_WORDS = WAKE_WORDS + EXTRA_WAKE_WORDS

# TTS
JARVIS_VOICE = os.getenv("JARVIS_VOICE", "en-GB-RyanNeural")
JARVIS_RATE = os.getenv("JARVIS_RATE", "+0%")
JARVIS_PITCH = os.getenv("JARVIS_PITCH", "+0Hz")
