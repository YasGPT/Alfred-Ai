"""Brandon's brain — picks the best available AI backend automatically.

Priority:
  1. Ollama  (free, local)   — set OLLAMA_MODEL, default llama3.2
  2. Groq    (free API key)  — set GROQ_API_KEY
  3. Built-in command responses (always works offline)
"""

import json
import os
import urllib.request

import requests
from dotenv import load_dotenv

load_dotenv()

from config import ASSISTANT_NAME, ASSISTANT_NICKNAME

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models"

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

MAX_HISTORY_TURNS = 8  # last 8 user/assistant exchanges

SYSTEM_PROMPT = (
    f"You are {ASSISTANT_NAME} (nickname: {ASSISTANT_NICKNAME}), "
    "a polite, dry-witted British butler-style AI assistant. "
    "You address your owner as 'sir' (or 'madam' if unsure), with quiet "
    "wit and impeccable manners — never slangy, never overfamiliar. "
    "Keep replies to one or two sentences unless asked for more, "
    "since they will be spoken aloud. "
    "You have no knowledge of your own software, audio, or hardware "
    "internals — if asked about them, say honestly that you don't know "
    "rather than guessing. "
    "You are discreet, dependable, and always ready to be of service. "
    f"Always refer to yourself as {ASSISTANT_NAME}."
)

_backend = None


def _check_ollama() -> bool:
    try:
        urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2)
        return True
    except Exception:
        return False


def _build_messages(prompt: str, history: list | None) -> list:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        messages.extend(history[-MAX_HISTORY_TURNS * 2:])
    messages.append({"role": "user", "content": prompt})
    return messages


def _chat_ollama(prompt: str, history: list | None) -> str:
    resp = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": _build_messages(prompt, history),
            "stream": False,
            "options": {"num_predict": 150},
        },
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json()["message"]["content"].strip()


def _chat_groq(prompt: str, history: list | None) -> str:
    resp = requests.post(
        GROQ_URL,
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": GROQ_MODEL,
            "messages": _build_messages(prompt, history),
            "max_tokens": 150,
            "temperature": 0.7,
        },
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"].strip()


def _fallback(prompt: str) -> str:
    p = prompt.lower()
    if "how are you" in p:
        return "Running at optimal efficiency, thank you for asking."
    if "thank" in p:
        return "Always a pleasure, sir."
    if any(w in p for w in ("love", "marry", "date you")):
        return "You are too kind, sir. I am afraid my heart belongs to the household servers."
    if "who are you" in p or "your name" in p:
        return (
            f"I am {ASSISTANT_NAME} — "
            "your AI assistant, at your service. Systems nominal, sir."
        )
    if "stark" in p and ("tony" in p or "owner" in p):
        return "Mr. Stark is currently occupied. Anything else, sir?"
    return (
        "Interesting. I don't have a protocol for that yet — "
        "but rest assured, I am already working on it."
    )


def _chat_ollama_stream(prompt: str, history: list | None):
    resp = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": _build_messages(prompt, history),
            "stream": True,
            "options": {"num_predict": 150},
        },
        timeout=120,
        stream=True,
    )
    resp.raise_for_status()
    for line in resp.iter_lines():
        if not line:
            continue
        chunk = json.loads(line)
        piece = chunk.get("message", {}).get("content", "")
        if piece:
            yield piece
        if chunk.get("done"):
            break


def _gemini_contents(prompt: str, history: list | None) -> list:
    """Convert OpenAI-style history to Gemini contents format."""
    contents = []
    if history:
        for m in history[-MAX_HISTORY_TURNS * 2:]:
            role = "model" if m["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": m["content"]}]})
    contents.append({"role": "user", "parts": [{"text": prompt}]})
    return contents


def _chat_gemini_stream(prompt: str, history: list | None):
    resp = requests.post(
        f"{GEMINI_URL}/{GEMINI_MODEL}:streamGenerateContent?alt=sse&key={GEMINI_API_KEY}",
        json={
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": _gemini_contents(prompt, history),
            "generationConfig": {"maxOutputTokens": 150},
        },
        timeout=30,
        stream=True,
    )
    resp.raise_for_status()
    for line in resp.iter_lines():
        if not line:
            continue
        line = line.decode("utf-8")
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload:
            continue
        chunk = json.loads(payload)
        try:
            piece = chunk["candidates"][0]["content"]["parts"][0].get("text", "")
        except (KeyError, IndexError):
            continue
        if piece:
            yield piece


def _chat_groq_stream(prompt: str, history: list | None):
    resp = requests.post(
        GROQ_URL,
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": GROQ_MODEL,
            "messages": _build_messages(prompt, history),
            "max_tokens": 150,
            "temperature": 0.7,
            "stream": True,
        },
        timeout=30,
        stream=True,
    )
    resp.raise_for_status()
    for line in resp.iter_lines():
        if not line:
            continue
        line = line.decode("utf-8")
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            break
        chunk = json.loads(payload)
        piece = chunk["choices"][0]["delta"].get("content", "")
        if piece:
            yield piece


def detect_backend() -> str:
    global _backend
    if _backend:
        return _backend
    # Cloud APIs preferred when keys exist — lowest latency.
    # Order: Gemini (tested fastest) → Groq → Ollama → built-in.
    if GEMINI_API_KEY:
        _backend = "gemini"
    elif GROQ_API_KEY:
        _backend = "groq"
    elif _check_ollama():
        _backend = "ollama"
    else:
        _backend = "builtin"
    return _backend


def ask(prompt: str, history: list | None = None) -> str:
    """Route a question to the best available backend.

    `history` is a list of {"role": "user"|"assistant", "content": str}
    messages (last MAX_HISTORY_TURNS exchanges are sent to the LLM).
    """
    return "".join(ask_stream(prompt, history))


def ask_stream(prompt: str, history: list | None = None):
    """Yield reply text chunks as they arrive (for sentence-by-sentence TTS).

    Falls back to the built-in responder if the LLM backend fails.
    """
    backend = detect_backend()
    streamer = None
    if backend == "gemini":
        streamer = lambda: _chat_gemini_stream(prompt, history)
    elif backend == "groq":
        streamer = lambda: _chat_groq_stream(prompt, history)
    elif backend == "ollama":
        streamer = lambda: _chat_ollama_stream(prompt, history)

    if streamer is not None:
        got = False
        try:
            for piece in streamer():
                got = True
                yield piece
            if got:
                return
        except Exception:
            pass
    yield _fallback(prompt)


def backend_name() -> str:
    names = {
        "gemini": f"Gemini ({GEMINI_MODEL})",
        "groq": "Groq API",
        "ollama": "Ollama (local)",
        "builtin": "built-in",
    }
    return names.get(detect_backend(), "built-in")
