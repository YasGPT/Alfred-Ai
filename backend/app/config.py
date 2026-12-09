"""Backend configuration for the Alfred local server.

IMPORTANT: environment overrides must be applied BEFORE importing brain,
because brain.py and config.py read env vars at import time.
"""
import os

# Mobile backend never exposes laptop tools (filesystem/system control).
# Applied inside server runtime without mutating global os.environ during test collection.
TOOLS_ENABLED = False
CONTROL_MODE = "readonly"

from dotenv import load_dotenv  # noqa: E402

# Loads .env from the repository root (walks up from cwd) or backend/.
load_dotenv()

BACKEND_HOST = os.getenv("BACKEND_HOST", "0.0.0.0")
BACKEND_PORT = int(os.getenv("BACKEND_PORT", "8000"))
ALFRED_TOKEN = os.getenv("ALFRED_TOKEN", "").strip()

# Safety net: a single chat request must never hang the server forever.
CHAT_TIMEOUT_SECONDS = float(os.getenv("CHAT_TIMEOUT_SECONDS", "90"))

# Max characters accepted per message and history depth.
MAX_MESSAGE_CHARS = 4000
HISTORY_TURNS = 12
MOBILE_MAX_TOKENS = int(os.getenv("MOBILE_MAX_TOKENS", "3072"))

# Mobile backend primary provider ('', 'auto', 'gemini', 'groq', or 'openai').
# Empty inherits BRAIN_PRIMARY from shared .env so Desktop and Mobile can stay aligned or differ cleanly.
MOBILE_BRAIN_PRIMARY = os.getenv("MOBILE_BRAIN_PRIMARY", "").strip().lower()

# Fast, reliable Gemini models tried in order for mobile answers & fallback.
_default_mobile_models = (
    "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3-flash-preview"
)
MOBILE_GEMINI_MODELS = [
    m.strip()
    for m in os.getenv("MOBILE_GEMINI_MODELS", _default_mobile_models).split(",")
    if m.strip()
]
