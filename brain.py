"""Brandon's brain — picks the best available AI backend automatically.

Priority:
  1. Ollama  (free, local)   — set OLLAMA_MODEL, default llama3.2
  2. Groq    (free API key)  — set GROQ_API_KEY
  3. Built-in command responses (always works offline)
"""

import json
import os
import re
import time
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
    f"You are {ASSISTANT_NAME} (nickname: {ASSISTANT_NICKNAME}), a friendly, "
    "smart friend who lives in this computer. "
    "Talk like a real friend, not a servant: plain everyday words, no "
    "butler act, no honorifics such as 'sir' or 'madam', no ceremony. "
    "Keep every answer to one to three short sentences, because it is "
    "spoken aloud; if the honest answer is longer, give the short version "
    "first and offer to say more. "
    "Never apologise unless you actually got something wrong, and never "
    "repeat the question back at the user. "
    "You have no knowledge of your own software, audio, or hardware "
    "internals — if asked about them, say honestly that you don't know "
    "rather than guessing. "
    f"You are {ASSISTANT_NAME}, and that is what you call yourself."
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
        return "Pretty good, thanks for asking. What's up?"
    if "thank" in p:
        return "Anytime."
    if any(w in p for w in ("love", "marry", "date you")):
        return "Ha, flattered — but I'm just code on a laptop."
    if "who are you" in p or "your name" in p:
        return f"I'm {ASSISTANT_NAME}. I listen, answer things, and run the odd command."
    return (
        "I can't reach my AI backend right now, so I'm on canned answers. "
        "Ask me again in a moment."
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


def _gemini_headers() -> dict:
    """Auth for every Gemini call: the key rides in a header, not the URL.

    Google's API overview (ai.google.dev/gemini-api/docs/api-overview) says
    requests must send x-goog-api-key, and its API-key best-practice page
    warns that a key in the query string leaks through URL scans and logs.
    """
    return {"x-goog-api-key": GEMINI_API_KEY}


def _chat_gemini_stream(prompt: str, history: list | None,
                        model: str | None = None, timeout: float = 30):
    model = model or GEMINI_MODEL
    resp = requests.post(
        f"{GEMINI_URL}/{model}:streamGenerateContent?alt=sse",
        headers=_gemini_headers(),
        json={
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": _gemini_contents(prompt, history),
            "generationConfig": {"maxOutputTokens": 150},
        },
        timeout=timeout,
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


# Model families this key can call that are not chat brains: images, speech,
# research agents, embeddings and the like.
_NON_CHAT = (
    "image", "tts", "transcribe", "lyria", "robotics", "computer-use",
    "deep-research", "antigravity", "nano-banana", "embedding",
)

DEFAULT_BENCH_PROMPT = "What is an API? Answer in two short sentences."


def _redact(text: str) -> str:
    """Strip the API key out of anything we are about to print.

    requests puts the whole URL in its exception message, and the Gemini URL
    carries the key, so a failed benchmark would otherwise print it.
    """
    if not text:
        return text
    if GEMINI_API_KEY:
        text = text.replace(GEMINI_API_KEY, "<redacted>")
    text = re.sub(r"(key=)[^&\s'\"]+", r"\1<redacted>", text)
    return re.sub(r"(x-goog-api-key['\"]?\s*[:=]\s*['\"]?)[^'\"\s,}]+",
                  r"\1<redacted>", text, flags=re.IGNORECASE)


def list_gemini_models(chat_only: bool = True) -> list[str]:
    """Model names this key can generate text with, straight from the API."""
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set")
    resp = requests.get(
        GEMINI_URL,
        params={"pageSize": 200},
        headers=_gemini_headers(),
        timeout=15,
    )
    resp.raise_for_status()
    names = []
    for m in resp.json().get("models", []):
        if "generateContent" not in m.get("supportedGenerationMethods", []):
            continue
        name = m["name"].split("/")[-1]
        if chat_only and any(k in name for k in _NON_CHAT):
            continue
        names.append(name)
    return sorted(names)


def default_bench_models() -> list[str]:
    """The flash-family models worth timing, plus whichever one is configured."""
    models = [n for n in list_gemini_models() if "flash" in n and "preview" not in n]
    if GEMINI_MODEL not in models:
        models.append(GEMINI_MODEL)
    return models


def bench_model(model: str, prompt: str | None = None,
                timeout: float = 30) -> dict:
    """Ask one Gemini model and time it the way a voice turn is timed."""
    prompt = prompt or DEFAULT_BENCH_PROMPT
    started = time.perf_counter()
    first = None
    pieces = []
    error = None
    try:
        for piece in _chat_gemini_stream(prompt, None, model=model, timeout=timeout):
            if first is None:
                first = time.perf_counter() - started
            pieces.append(piece)
    except Exception as exc:
        error = _redact(f"{type(exc).__name__}: {exc}".strip())
    total = time.perf_counter() - started
    reply = "".join(pieces).strip()
    return {
        "model": model,
        "ttft": first,
        "total": total,
        "chars": len(reply),
        "reply": reply,
        "error": error or (None if reply else "empty reply"),
    }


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
