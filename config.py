"""Central configuration — single source of truth for the assistant."""

import os
import sys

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
SESSION_TIMEOUT = int(os.getenv("SESSION_TIMEOUT", "90"))

# Microphone: None = system default, or integer device index.
_mic = os.getenv("MIC_INDEX", "").strip()
MIC_INDEX = int(_mic) if _mic else None

# TTS
JARVIS_VOICE = os.getenv("JARVIS_VOICE", "en-GB-RyanNeural")
JARVIS_RATE = os.getenv("JARVIS_RATE", "+0%")
JARVIS_PITCH = os.getenv("JARVIS_PITCH", "+0Hz")

# --- Listening (speech cut-off tuning) ---
# How long a pause ends the utterance. The library default (0.8s) cuts people
# off mid-sentence; 1.1s tolerates a breath without waiting forever.
PAUSE_THRESHOLD = float(os.getenv("PAUSE_THRESHOLD", "1.1"))
# Hard cap on a single utterance, in seconds.
PHRASE_TIME_LIMIT = float(os.getenv("PHRASE_TIME_LIMIT", "10"))
# In-session utterances are whole questions — allow pauses without hanging for 45s.
SESSION_PHRASE_TIME_LIMIT = float(os.getenv("SESSION_PHRASE_TIME_LIMIT", "20"))
# Longest single listen inside a session; also capped by the time left.
SESSION_LISTEN_TIMEOUT = float(os.getenv("SESSION_LISTEN_TIMEOUT", "20"))
# Extra window granted after a misheard utterance, so it can't end a session.
SESSION_MISS_GRACE = float(os.getenv("SESSION_MISS_GRACE", "12"))
# Adaptive energy tracking re-derived the threshold mid-conversation
# (801 -> 1772) and left the mic deaf after a quiet reply. Off by default:
# the mic is calibrated once at startup and on "recalibrate" instead.
DYNAMIC_ENERGY = os.getenv("DYNAMIC_ENERGY", "0").strip().lower() in (
    "1", "true", "yes", "on"
)
# Clamp for the calibrated threshold so a noisy room can't pin it out of range.
ENERGY_MIN = float(os.getenv("ENERGY_MIN", "200"))
ENERGY_MAX = float(os.getenv("ENERGY_MAX", "3500"))

# --- End of phrase: voice activity, not loudness ---
# The energy method above ends a phrase when the mic stays under a threshold
# frozen at startup. In a room louder than that threshold the pause is never
# seen and each listen runs to PHRASE_TIME_LIMIT instead (the 32-34s gaps in
# command_log.jsonl). With VAD the phrase ends VAD_HANGOVER seconds after the
# last voiced frame, at any room loudness. 0 = use the energy method.
VAD_ENABLED = os.getenv("VAD_ENABLED", "1").strip().lower() in (
    "1", "true", "yes", "on"
)
# Silence after the last voiced frame that ends the phrase. Must stay above the
# longest pause inside a sentence: measured 480ms on synthesised speech.
VAD_HANGOVER = float(os.getenv("VAD_HANGOVER", "0.7"))
# Balanced hesitation window inside active voice sessions: closes within 1.2s of silence
# (longer incomplete tails are stitched automatically) so replies always arrive well under 5s.
SESSION_VAD_HANGOVER = float(os.getenv("SESSION_VAD_HANGOVER", "1.2"))
SESSION_PAUSE_THRESHOLD = float(os.getenv("SESSION_PAUSE_THRESHOLD", "1.4"))
# 0 = most permissive, 3 = strictest about calling a frame non-speech.
VAD_AGGRESSIVENESS = int(os.getenv("VAD_AGGRESSIVENESS", "2"))
VAD_MIN_RMS = float(os.getenv("VAD_MIN_RMS", "340"))
VAD_EXTEND_RUN = int(os.getenv("VAD_EXTEND_RUN", "5"))

# --- Tools & Function Calling ---
TOOLS_ENABLED = os.getenv("TOOLS_ENABLED", "1").strip().lower() in (
    "1", "true", "yes", "on"
)
CONTROL_MODE = os.getenv("CONTROL_MODE", "assistant").strip().lower()

# Allowed filesystem roots for read-only tools (comma-separated).
# Default: user profile (C:\Users\acer) and D:\ data drive.
_default_roots = f"{os.path.expanduser('~')},D:\\"
TOOL_ROOTS = [
    os.path.realpath(os.path.abspath(r.strip()))
    for r in os.getenv("TOOL_ROOTS", _default_roots).split(",")
    if r.strip()
]
TOOL_MAX_CALLS_PER_TURN = int(os.getenv("TOOL_MAX_CALLS_PER_TURN", "6"))
TOOL_TURN_DEADLINE = float(os.getenv("TOOL_TURN_DEADLINE", "28.0"))
TOOL_CALL_TIMEOUT = float(os.getenv("TOOL_CALL_TIMEOUT", "6.0"))
TOOL_CONFIRM_TIMEOUT = float(os.getenv("TOOL_CONFIRM_TIMEOUT", "15.0"))
TOOL_MAX_FILES_WALKED = int(os.getenv("TOOL_MAX_FILES_WALKED", "20000"))

# --- Central Data Directory ---
try:
    from job_assistant.data_dir import get_data_dir
    DATA_DIR = get_data_dir()
except Exception as _data_dir_err:
    print(f"[config] WARNING: Invalid ALFRED_DATA_DIR: {_data_dir_err}", file=sys.stderr)
    DATA_DIR = None


