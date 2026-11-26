"""Brandon's brain — picks the best available AI backend automatically.

Priority:
  1. Ollama  (free, local)   — set OLLAMA_MODEL, default llama3.2
  2. Groq    (free API key)  — set GROQ_API_KEY
  3. Built-in command responses (always works offline)
"""

import json
import os
import re
import statistics
import time
import urllib.request

import requests
from dotenv import load_dotenv

load_dotenv()

from config import ASSISTANT_NAME, ASSISTANT_NICKNAME
import config
import tools

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models"
# Fallback order, comma separated. Empty = just GEMINI_MODEL.
GEMINI_MODELS = os.getenv("GEMINI_MODELS", "")
# One retry per model after a 429/503; how long to wait first.
GEMINI_RETRY_DELAY = 1.0
try:
    GEMINI_RETRY_DELAY = float(
        os.getenv("GEMINI_RETRY_DELAY") or GEMINI_RETRY_DELAY)
except ValueError:
    pass
RETRYABLE_STATUS = (429, 503)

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
    "When asked or challenged about your capabilities, state only facts about "
    "your actual tools and built-in commands. Never pretend to have abilities "
    "you lack, and never agree to do something just to please the user if you "
    "cannot actually do it. "
    f"You are {ASSISTANT_NAME}, and that is what you call yourself."
)

FALLBACK_SPOKEN_ALERT = "I couldn't reach my main brain, so my backup brain is answering. "
FALLBACK_SYSTEM_NOTE = (
    "NOTE: You are a fallback text-only model. You have NO tools and NO access to this computer's "
    "filesystem or system controls. You must never claim, offer, or pretend to control the laptop, "
    "check files, or run commands."
)

_backend = None

# What actually answered the last turn: for the [timing] line and the log.
LAST_ANSWER = {"backend": None, "model": None, "retries": 0,
               "failed": [], "partial": False}

# Indirection so tests can skip the retry wait without patching the clock.
_sleep = time.sleep


def _check_ollama() -> bool:
    try:
        urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2)
        return True
    except Exception:
        return False


def _build_messages(prompt: str, history: list | None,
                    is_fallback: bool = False) -> list:
    system_content = SYSTEM_PROMPT
    if is_fallback:
        system_content = f"{SYSTEM_PROMPT}\n\n{FALLBACK_SYSTEM_NOTE}"
    messages = [{"role": "system", "content": system_content}]
    if history:
        messages.extend(history[-MAX_HISTORY_TURNS * 2:])
    messages.append({"role": "user", "content": prompt})
    return messages


def _chat_ollama(prompt: str, history: list | None,
                 is_fallback: bool = False) -> str:
    resp = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": _build_messages(prompt, history, is_fallback=is_fallback),
            "stream": False,
            "options": {"num_predict": 150},
        },
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json()["message"]["content"].strip()


def _chat_groq(prompt: str, history: list | None,
               is_fallback: bool = False) -> str:
    resp = requests.post(
        GROQ_URL,
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": GROQ_MODEL,
            "messages": _build_messages(prompt, history, is_fallback=is_fallback),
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


def _chat_ollama_stream(prompt: str, history: list | None,
                        is_fallback: bool = False):
    resp = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": _build_messages(prompt, history, is_fallback=is_fallback),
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


def _chunk_text(chunk: dict) -> str:
    """The visible text in one streamed chunk.

    A chunk can carry several parts, and thinking models add parts marked
    `thought` that must not be spoken. Reading only parts[0] silently dropped
    text from the answer - the four-prompt benchmark is what exposed it.
    """
    try:
        parts = chunk["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError):
        return ""
    return "".join(
        part.get("text") or ""
        for part in parts
        if not part.get("thought")
    )


def _chunk_function_call_parts(chunk: dict) -> list[dict]:
    """Extract any candidate content parts that contain a functionCall."""
    try:
        parts = chunk["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError):
        return []
    return [p for p in parts if isinstance(p, dict) and "functionCall" in p]


def _chunk_function_calls(chunk: dict) -> list[dict]:
    """Extract any functionCall items in this streamed chunk."""
    return [p["functionCall"] for p in _chunk_function_call_parts(chunk)]


def _gemini_headers() -> dict:

    """Auth for every Gemini call: the key rides in a header, not the URL.

    Google's API overview (ai.google.dev/gemini-api/docs/api-overview) says
    requests must send x-goog-api-key, and its API-key best-practice page
    warns that a key in the query string leaks through URL scans and logs.
    """
    return {"x-goog-api-key": GEMINI_API_KEY}


def _chat_gemini_stream(prompt: str, history: list | None,
                        model: str | None = None, timeout: float = 30,
                        system: str | None = None, max_tokens: int = 150,
                        temperature: float | None = None,
                        enable_tools: bool = True):
    """Stream one Gemini reply, handling up to 1 tool round + 1 answer round.

    `system=None` uses Alfred's voice prompt; `system=""` sends none.
    """
    model = model or GEMINI_MODEL
    if system is None:
        system = SYSTEM_PROMPT
    contents = _gemini_contents(prompt, history)
    body = {"contents": contents}
    if system:
        body["system_instruction"] = {"parts": [{"text": system}]}
    generation = {"maxOutputTokens": max_tokens}
    if temperature is not None:
        generation["temperature"] = temperature
    body["generationConfig"] = generation

    turn_start = time.perf_counter()
    turn_deadline = config.TOOL_TURN_DEADLINE

    decls = tools.get_gemini_declarations() if (enable_tools and config.TOOLS_ENABLED) else []
    if decls:
        body["tools"] = decls

    resp = requests.post(
        f"{GEMINI_URL}/{model}:streamGenerateContent?alt=sse",
        headers=_gemini_headers(),
        json=body,
        timeout=timeout,
        stream=True,
    )
    resp.raise_for_status()

    function_call_parts = []
    saw_function_call = False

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
        fc_parts = _chunk_function_call_parts(chunk)
        if fc_parts:
            saw_function_call = True
            function_call_parts.extend(fc_parts)
            continue
        if not saw_function_call:
            piece = _chunk_text(chunk)
            if piece:
                yield piece

    if not function_call_parts:
        return

    # Check whole-turn deadline (12 s)
    if time.perf_counter() - turn_start >= turn_deadline:
        yield "That took too long, ask me again."
        return

    # Limit to max 4 tool calls per turn (Hard Rule 7)
    if len(function_call_parts) > config.TOOL_MAX_CALLS_PER_TURN:
        function_call_parts = function_call_parts[:config.TOOL_MAX_CALLS_PER_TURN]

    # Execute tools locally
    tool_results = []
    for part in function_call_parts:
        if time.perf_counter() - turn_start >= turn_deadline:
            tool_results.append({"error": "Turn deadline exceeded."})
            continue
        fc = part.get("functionCall") or {}
        t_name = fc.get("name", "")
        t_args = fc.get("args") or {}
        res = tools.execute_tool(t_name, t_args)
        tool_results.append(res)

    elapsed = time.perf_counter() - turn_start
    if elapsed >= turn_deadline:
        yield "That took too long, ask me again."
        return

    # Round 2: feed tool responses back to Gemini without tools parameter (guarantee answer)
    # The model turn MUST preserve the exact parts (including thoughtSignature and id) from the candidate.
    response_parts = []
    for part, res in zip(function_call_parts, tool_results):
        fc = part.get("functionCall") or {}
        fn_name = fc.get("name", "")
        fr = {
            "name": fn_name,
            "response": {"name": fn_name, "content": res},
        }
        call_id = part.get("id") or fc.get("id")
        if call_id:
            fr["id"] = call_id
        response_parts.append({"functionResponse": fr})

    round2_contents = list(contents)
    round2_contents.append({
        "role": "model",
        "parts": function_call_parts,
    })
    round2_contents.append({
        "role": "user",
        "parts": response_parts,
    })

    body_round2 = {"contents": round2_contents}
    if system:
        body_round2["system_instruction"] = {"parts": [{"text": system}]}
    body_round2["generationConfig"] = generation

    rem_timeout = max(1.0, min(timeout, turn_deadline - (time.perf_counter() - turn_start)))
    resp2 = requests.post(
        f"{GEMINI_URL}/{model}:streamGenerateContent?alt=sse",
        headers=_gemini_headers(),
        json=body_round2,
        timeout=rem_timeout,
        stream=True,
    )
    resp2.raise_for_status()

    for line in resp2.iter_lines():
        if not line:
            continue
        line = line.decode("utf-8")
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload:
            continue
        piece = _chunk_text(json.loads(payload))
        if piece:
            yield piece



def _chat_groq_stream(prompt: str, history: list | None,
                      is_fallback: bool = False):
    resp = requests.post(
        GROQ_URL,
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": GROQ_MODEL,
            "messages": _build_messages(prompt, history, is_fallback=is_fallback),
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

# The proper comparison: one prompt of each kind that matters for a voice
# assistant - reasoning, fact-lookup, a long friendly explanation, and Tamil.
BENCH_PROMPTS = [
    ("reasoning",
     "A small shop's electricity bill doubled this summer even though it kept "
     "the same lights and machines. Give two plausible explanations and say "
     "which one to check first."),
    ("factual",
     "What is the capital of Australia, which river runs through it, and what "
     "is that city best known for?"),
    ("friend",
     "Explain how a fridge keeps food cold, like you're telling a friend who "
     "knows no physics. Four or five sentences, no jargon."),
    ("tamil",
     "தமிழில் பதில் சொல்லுங்கள்: நல்ல தூக்கம் வர என்ன செய்ய வேண்டும்? "
     "நான்கு அல்லது ஐந்து வாக்கியங்களில், ஒரு நண்பருக்குச் சொல்வது போல் "
     "விளக்குங்கள்."),
]

# The models asked for in the comparison; override on the command line.
BENCH_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
]


def _median(values) -> float | None:
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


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
                timeout: float = 30, **stream_options) -> dict:
    """Ask one Gemini model once, timing the first chunk and the whole reply.

    `stream_options` go straight to _chat_gemini_stream (`system`,
    `max_tokens`, `temperature`). `chunks` and `chunk_times` show whether a
    long answer really streams or lands in one piece.
    """
    prompt = prompt or DEFAULT_BENCH_PROMPT
    started = time.perf_counter()
    first = None
    pieces = []
    chunk_times = []
    error = None
    try:
        for piece in _chat_gemini_stream(prompt, None, model=model,
                                         timeout=timeout, **stream_options):
            now = time.perf_counter() - started
            if first is None:
                first = now
            chunk_times.append(now)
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
        "chunks": len(pieces),
        "chunk_times": chunk_times,
        "reply": reply,
        "error": error or (None if reply else "empty reply"),
    }


def bench_matrix(models: list[str] | None = None, prompts=None, runs: int = 3,
                 timeout: float = 45, on_row=None) -> list[dict]:
    """Time every model on every prompt `runs` times, keeping each attempt.

    A failed run is kept (with its error) but left out of the medians.
    """
    models = list(models or BENCH_MODELS)
    prompts = list(prompts or BENCH_PROMPTS)
    rows = []
    for model in models:
        for key, prompt in prompts:
            attempts = [
                bench_model(model, prompt, timeout=timeout, system="",
                            max_tokens=1024, temperature=0)
                for _ in range(runs)
            ]
            ok = [a for a in attempts if a["error"] is None]
            row = {
                "model": model,
                "prompt": key,
                "attempts": attempts,
                "ttft": _median(a["ttft"] for a in ok),
                "total": _median(a["total"] for a in ok),
                "chunks": _median(a["chunks"] for a in ok),
                "chars": _median(a["chars"] for a in ok),
                "ok": len(ok),
            }
            rows.append(row)
            if on_row is not None:
                on_row(row)
    return rows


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


def gemini_models() -> list[str]:
    """Models to try, in order: GEMINI_MODELS if set, else GEMINI_MODEL."""
    configured = [m.strip() for m in GEMINI_MODELS.split(",") if m.strip()]
    return configured or [GEMINI_MODEL]


def _status_code(exc: Exception) -> int | None:
    """HTTP status behind a requests error, if there is one."""
    return getattr(getattr(exc, "response", None), "status_code", None)


def _retryable(exc: Exception) -> bool:
    return _status_code(exc) in RETRYABLE_STATUS


class AllModelsFailed(RuntimeError):
    """Every configured Gemini model refused; reasons are in .failures."""

    def __init__(self, failures: list[str]):
        self.failures = list(failures)
        super().__init__("; ".join(failures) or "no Gemini model configured")


def _stream_gemini(prompt: str, history: list | None):
    """Yield text from the first Gemini model that answers.

    Each model gets one retry after a 429/503, then the next model in
    GEMINI_MODELS is tried. Raises AllModelsFailed when none of them work.
    """
    failures = []
    for model in gemini_models():
        for attempt in (1, 2):
            started = False
            try:
                for piece in _chat_gemini_stream(prompt, history, model=model):
                    started = True
                    yield piece
            except Exception as exc:
                failures.append(
                    _redact(f"{model}: {type(exc).__name__}: {exc}").strip())
                LAST_ANSWER["failed"] = list(failures)
                if started:
                    # Part of the answer is already out; switching models now
                    # would splice two different answers together.
                    LAST_ANSWER.update(backend="gemini", model=model,
                                       partial=True)
                    return
                if attempt == 1 and _retryable(exc):
                    LAST_ANSWER["retries"] += 1
                    print(f"[brain] {model} busy ({_status_code(exc)}), "
                          f"retrying in {GEMINI_RETRY_DELAY:.1f}s", flush=True)
                    _sleep(GEMINI_RETRY_DELAY)
                    continue
                break
            else:
                if started:
                    LAST_ANSWER.update(backend="gemini", model=model)
                    return
                failures.append(f"{model}: empty reply")
                LAST_ANSWER["failed"] = list(failures)
                break
    raise AllModelsFailed(failures)


def _stream_from(backend: str, factory, errors: list[str],
                 model: str | None = None):
    """Yield one backend's stream, recording the failure instead of raising."""
    produced = False
    try:
        for piece in factory():
            produced = True
            yield piece
    except Exception as exc:
        errors.append(_redact(f"{backend}: {type(exc).__name__}: {exc}"))
        if produced:
            LAST_ANSWER.update(backend=backend, partial=True)
            if model:
                LAST_ANSWER["model"] = model
        return
    if produced:
        LAST_ANSWER["backend"] = backend
        if model:
            LAST_ANSWER["model"] = model
    else:
        errors.append(f"{backend}: empty reply")


def _ollama_available() -> bool:
    return _backend == "ollama" or _check_ollama()


def ask_stream(prompt: str, history: list | None = None):
    """Yield reply text chunks as they arrive (for sentence-by-sentence TTS).

    Walks the chain on failure: each Gemini model with one retry on 429/503,
    then the next model, then Groq, then Ollama, then the built-in replies.
    LAST_ANSWER records which backend and model actually answered.
    """
    LAST_ANSWER.clear()
    LAST_ANSWER.update(backend=None, model=None, retries=0,
                       failed=[], partial=False)
    errors: list[str] = []

    if GEMINI_API_KEY:
        produced = False
        for piece in _stream_from(
                "gemini", lambda: _stream_gemini(prompt, history), errors):
            produced = True
            yield piece
        if produced:
            return

    # If Gemini was attempted and failed, any subsequent backend is a fallback
    is_fallback = bool(GEMINI_API_KEY and errors)
    fallback_spoken = False

    if GROQ_API_KEY:
        produced = False
        for piece in _stream_from(
                "groq", lambda: _chat_groq_stream(prompt, history, is_fallback=is_fallback), errors,
                model=GROQ_MODEL):
            if is_fallback and not fallback_spoken:
                yield FALLBACK_SPOKEN_ALERT
                fallback_spoken = True
            produced = True
            yield piece
        if produced:
            return

    if _ollama_available():
        produced = False
        for piece in _stream_from(
                "ollama", lambda: _chat_ollama_stream(prompt, history, is_fallback=is_fallback), errors,
                model=OLLAMA_MODEL):
            if is_fallback and not fallback_spoken:
                yield FALLBACK_SPOKEN_ALERT
                fallback_spoken = True
            produced = True
            yield piece
        if produced:
            return

    LAST_ANSWER["backend"] = "builtin"
    LAST_ANSWER["failed"] = errors
    if is_fallback and not fallback_spoken:
        yield FALLBACK_SPOKEN_ALERT
    yield _fallback(prompt)


def backend_name() -> str:
    """Name the backend that answered the last turn (or the one that would)."""
    backend = LAST_ANSWER.get("backend")
    model = LAST_ANSWER.get("model")
    if backend == "gemini":
        return f"Gemini ({model or GEMINI_MODEL})"
    if backend == "groq":
        return f"Groq ({GROQ_MODEL})"
    if backend == "ollama":
        return f"Ollama ({OLLAMA_MODEL})"
    if backend == "builtin":
        return "built-in"
    names = {
        "gemini": f"Gemini ({GEMINI_MODEL})",
        "groq": "Groq API",
        "ollama": "Ollama (local)",
        "builtin": "built-in",
    }
    return names.get(detect_backend(), "built-in")
