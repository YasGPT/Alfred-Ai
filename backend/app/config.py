"""Backend configuration for the Alfred local server.

IMPORTANT: environment overrides must be applied BEFORE importing brain,
because brain.py and config.py read env vars at import time.
"""
import os

# Mobile backend never exposes laptop tools (filesystem/system control).
os.environ.setdefault("TOOLS_ENABLED", "0")
os.environ.setdefault("CONTROL_MODE", "readonly")

from dotenv import load_dotenv  # noqa: E402

# Loads .env from the repository root (walks up from cwd) or backend/.
load_dotenv()

BACKEND_HOST = os.getenv("BACKEND_HOST", "0.0.0.0")
BACKEND_PORT = int(os.getenv("BACKEND_PORT", "8000"))
ALFRED_TOKEN = os.getenv("ALFRED_TOKEN", "").strip()

# Safety net: a single chat request must never hang the server forever.
CHAT_TIMEOUT_SECONDS = float(os.getenv("CHAT_TIMEOUT_SECONDS", "90"))

MAX_MESSAGE_CHARS = 4000
HISTORY_TURNS = 12
