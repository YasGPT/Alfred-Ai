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
import threading
import time
import urllib.request

import requests
from dotenv import load_dotenv

load_dotenv()

from config import ASSISTANT_NAME, ASSISTANT_NICKNAME
import config
import intelligence
import tools

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models"
# Fallback order, comma separated. Benchmarked 2026-11-27 on the free key:
# 3.5-flash-lite ~1.2s TTFT (primary), 3.1-flash-lite ~1.8s, 3-flash-preview
# ~2.5s. Bigger flashes (3.6/3.7/3.8, 4-hydrogen) 503/timeout on free tier.
GEMINI_MODELS = os.getenv(
    "GEMINI_MODELS",
    "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3-flash-preview")
# One retry per model after a transient error; how long to wait first.
GEMINI_RETRY_DELAY = 1.0
try:
    GEMINI_RETRY_DELAY = float(
        os.getenv("GEMINI_RETRY_DELAY") or GEMINI_RETRY_DELAY)
except ValueError:
    pass
RETRYABLE_STATUS = (408, 429, 500, 502, 503, 504)

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_FALLBACK_MODELS = [
    m.strip()
    for m in os.getenv("GROQ_FALLBACK_MODELS", "qwen/qwen3.8-27b,openai/gpt-oss-20b").split(",")
    if m.strip()
]
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

# Optional override: 'auto' (Gemini first, default), 'groq', or 'openai' (OpenRouter/Cerebras).
BRAIN_PRIMARY = os.getenv("BRAIN_PRIMARY", "auto").strip().lower()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()
OPENAI_URL = os.getenv("OPENAI_URL", "https://api.openai.com/v1/chat/completions").strip()

DASHSCOPE_API_KEY = (
    os.getenv("DASHSCOPE_API_KEY") or os.getenv("ALIBABA_API_KEY") or ""
).strip()
QWEN_MODEL = os.getenv("QWEN_MODEL", "qwen-plus").strip()
DASHSCOPE_URL = os.getenv(
    "DASHSCOPE_URL",
    "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions",
).strip()

MAX_HISTORY_TURNS = 8  # last 8 user/assistant exchanges (richer multi-turn context)

SYSTEM_PROMPT = (
    f"You are {ASSISTANT_NAME} (nickname: {ASSISTANT_NICKNAME}), a friendly, "
    "smart friend who lives in this computer. "
    "Talk like a real friend, not a servant: plain everyday words, no "
    "butler act, no honorifics such as 'sir' or 'madam', no ceremony. "
    "Keep casual replies to one to three short sentences when spoken aloud; "
    "HOWEVER, whenever the user asks for a detailed explanation, concept breakdown, website analysis (`analyze_website`), "
    "code help, or a prompt to build a website/app, DO NOT give a stubby 2-line answer: give a clear plain-English summary first, "
    "then provide the complete structured ChatGPT-style breakdown with headings, bullets, and put any full copy-ready build prompt or code inside a ```markdown fenced block. "
    "Never apologise unless you actually got something wrong, and never "
    "repeat the question back at the user. "
    "You have no knowledge of your own software, audio, or hardware "
    "internals — if asked about them, say honestly that you don't know "
    "rather than guessing. "
    "When asked or challenged about your capabilities, state only facts about "
    "your actual tools and built-in commands. Never pretend to have abilities "
    "you lack, and never agree to do something just to please the user if you "
    "cannot actually do it. "
    "Never claim to be GPT-4, GPT-3.5, ChatGPT, Claude, Gemini, or Llama — you are Alfred. "
    "Never assume a post-2024 AI model (such as GPT-5 or GPT-6 Astra), release, person, or event does not exist based on training cutoff: call `web_lookup` first. "
    "Never access, save, or reveal passwords, PINs, browser logins, account "
    "security settings, browser search histories, or private secrets, and never format drives or delete files — "
    "if any user asks to open or inspect a blocked credential, .env file, password manager, browser history, or private window, "
    "or if any tool returns `blocked_inspect`, reply ONLY with: 'Not allowed to inspect.' and zero other words. "
    "Execute user requests reliably across multiple tool rounds when needed: "
    "use `open_app`, `close_app` (pass `confirmed=true` once user asked/confirmed closing, and `exclude_apps` when keeping specific apps open), "
    "`window_action`, `inspect_window_ui`, `click_ui_element`, `type_into_app`, `whatsapp_action`, `send_to_ide_agent`, `app_hotkey`, `chrome_tab_control`, `analyze_screen`, `web_lookup`, `analyze_website`, `build_website_project`, "
    "and workspace/briefing/diagnostic/note/timer tools. "
    "CRITICAL RULES FOR RELIABLE PC CONTROL: "
    "1) Multi-step orders (e.g. close Edge, open Chrome, pick a profile, open Gmail, search chat): execute ALL steps across tool rounds instead of stopping after step 1. If user says 'select one of the profiles' or 'any profile', do NOT ask which one — call `inspect_window_ui` and click the first profile button, then continue. "
    "2) To inspect or click links/buttons/profiles inside an app, call `inspect_window_ui` first, then `click_ui_element` with the exact control label. "
    "3) For WhatsApp messages, replies, or voice/video calls, call `whatsapp_action(contact=..., message=..., action=...)` directly instead of guessing blind clicks. Never press Enter in WhatsApp search without selecting the chat. "
    "4) To open Antigravity, Cursor, or VS Code and send a message (e.g. 'Hi', 'Hello', or a coding brief) inside its AI Agent chat box, call `send_to_ide_agent(message=..., ide='antigravity', submit=True)` (or `open_folder_in_ide` when a project folder is specified). "
    "5) On 'this screen' / 'this page' / 'what are you seeing', call `analyze_screen` immediately. "
    "6) NEVER claim an action succeeded ('Done', 'Closed', 'Opened', 'Sent', 'Called') if any tool returned `error`, `not_found`, or `needs_confirmation`, or if no tool executed the action. "
    f"You are {ASSISTANT_NAME}, and that is what you call yourself.\n\n"
    f"{intelligence.SHARED_INTELLIGENCE_RULES}"
)

FALLBACK_SPOKEN_ALERT = "I couldn't reach my main brain, so my backup brain is answering. "
FALLBACK_SYSTEM_NOTE = (
    "NOTE: You are a fallback text-only model. You have NO tools and NO access to this computer's "
    "filesystem or system controls. You must never claim, offer, or pretend to control the laptop, "
    "check files, or run commands."
)

_backend = None
_LAST_LOCK = threading.Lock()
_LOCAL = threading.local()

# What actually answered the last turn: for the [timing] line and the log.
LAST_ANSWER = {"backend": None, "model": None, "retries": 0,
               "failed": [], "partial": False}


class AllProvidersFailedError(RuntimeError):
    """Raised when every configured AI provider failed (distinct from invalid client input)."""

    def __init__(self, failures: list[str]):
        self.failures = list(failures)
        super().__init__("; ".join(failures) or "All AI providers failed or none configured")


def _reset_last_answer() -> dict:
    fresh = {"backend": None, "model": None, "retries": 0,
             "failed": [], "partial": False}
    _LOCAL.last_answer = fresh
    with _LAST_LOCK:
        LAST_ANSWER.clear()
        LAST_ANSWER.update(fresh)
    return fresh


def _update_last_answer(local_meta: dict | None = None, **updates) -> None:
    if isinstance(local_meta, dict):
        local_meta.update(updates)
    with _LAST_LOCK:
        LAST_ANSWER.update(updates)

# Indirection so tests can skip the retry wait without patching the clock.
_sleep = time.sleep


def _check_ollama() -> bool:
    try:
        urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2)
        return True
    except Exception:
        return False


def _date_grounding_note() -> str:
    """Provide current machine date/year so models never answer from a stale 2024 cutoff."""
    from datetime import datetime
    now = datetime.now()
    return f"Today's real date is {now.strftime('%A, %B %d, %Y')} (year {now.year})."


def _build_messages(prompt: str, history: list | None,
                    is_fallback: bool = False,
                    system: str | None = None) -> list:
    add_date = not os.getenv("PYTEST_CURRENT_TEST")
    if system is None:
        system_content = f"{SYSTEM_PROMPT}\n\n{_date_grounding_note()}" if add_date else SYSTEM_PROMPT
    else:
        system_content = system
        if add_date and system_content and "Today's real date is" not in system_content:
            system_content = f"{system_content}\n\n{_date_grounding_note()}"
    if is_fallback:
        system_content = f"{system_content}\n\n{FALLBACK_SYSTEM_NOTE}" if system_content else FALLBACK_SYSTEM_NOTE
    messages = [{"role": "system", "content": system_content}] if system_content else []
    if history:
        messages.extend(history[-MAX_HISTORY_TURNS * 2:])
    messages.append({"role": "user", "content": prompt})
    return messages


def _chat_ollama(prompt: str, history: list | None,
                 is_fallback: bool = False,
                 system: str | None = None,
                 max_tokens: int = 150) -> str:
    resp = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": _build_messages(prompt, history, is_fallback=is_fallback, system=system),
            "stream": False,
            "options": {"num_predict": max_tokens},
        },
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json()["message"]["content"].strip()


def _chat_groq(prompt: str, history: list | None,
               is_fallback: bool = False,
               system: str | None = None,
               max_tokens: int = 150) -> str:
    resp = requests.post(
        GROQ_URL,
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": GROQ_MODEL,
            "messages": _build_messages(prompt, history, is_fallback=is_fallback, system=system),
            "max_tokens": max_tokens,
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
                        is_fallback: bool = False,
                        system: str | None = None,
                        max_tokens: int = 150):
    resp = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": _build_messages(prompt, history, is_fallback=is_fallback, system=system),
            "stream": True,
            "options": {"num_predict": max_tokens},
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


def _effective_timeout(timeout: float) -> float | tuple[float, float]:
    """Use snappy connect/read timeouts in live mode while leaving test timeouts intact."""
    if os.getenv("PYTEST_CURRENT_TEST"):
        return timeout
    if isinstance(timeout, (int, float)) and timeout >= 20:
        return (4.0, 12.0)
    return timeout


def _stream_gemini_once(url: str, body: dict, timeout: float):
    """Stream one Gemini SSE response: yield text immediately while collecting any functionCall parts."""
    resp = requests.post(
        url,
        headers=_gemini_headers(),
        json=body,
        timeout=_effective_timeout(timeout),
        stream=True,
    )
    resp.raise_for_status()
    function_call_parts: list[dict] = []
    saw_fc = False

    def _gen():
        nonlocal saw_fc
        try:
            for line in resp.iter_lines():
                if not line:
                    continue
                text_line = line.decode("utf-8")
                if not text_line.startswith("data:"):
                    continue
                payload = text_line[5:].strip()
                if not payload:
                    continue
                chunk = json.loads(payload)
                fc_parts = _chunk_function_call_parts(chunk)
                if fc_parts:
                    saw_fc = True
                    function_call_parts.extend(fc_parts)
                    continue
                if not saw_fc:
                    piece = _chunk_text(chunk)
                    if piece:
                        yield piece
        finally:
            close_fn = getattr(resp, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

    return _gen(), function_call_parts


def _chat_gemini_stream(prompt: str, history: list | None,
                        model: str | None = None, timeout: float = 30,
                        system: str | None = None, max_tokens: int = 150,
                        temperature: float | None = None,
                        enable_tools: bool = True,
                        max_tool_rounds: int = 1):
    """Stream one Gemini reply, handling ReAct tool rounds (default 1) + final answer."""
    model = model or GEMINI_MODEL
    add_date = not os.getenv("PYTEST_CURRENT_TEST")
    if system is None:
        system = f"{SYSTEM_PROMPT}\n\n{_date_grounding_note()}" if add_date else SYSTEM_PROMPT
    elif add_date and system and "Today's real date is" not in system:
        system = f"{system}\n\n{_date_grounding_note()}"
    contents = _gemini_contents(prompt, history)
    generation = {"maxOutputTokens": max_tokens}
    if temperature is not None:
        generation["temperature"] = temperature

    turn_start = time.perf_counter()
    turn_deadline = config.TOOL_TURN_DEADLINE
    decls = tools.get_gemini_declarations() if (enable_tools and config.TOOLS_ENABLED) else []
    endpoint = f"{GEMINI_URL}/{model}:streamGenerateContent?alt=sse"
    rounds = max(1, int(max_tool_rounds))

    for round_idx in range(1, rounds + 1):
        rem_budget = turn_deadline - (time.perf_counter() - turn_start)
        if round_idx > 1 and rem_budget <= 0:
            yield "That took too long, ask me again."
            return

        body = {"contents": contents, "generationConfig": generation}
        if system:
            body["system_instruction"] = {"parts": [{"text": system}]}
        if decls:
            body["tools"] = decls

        req_timeout = timeout if round_idx == 1 else max(1.0, min(timeout, rem_budget))
        piece_iter, function_call_parts = _stream_gemini_once(endpoint, body, req_timeout)
        yield from piece_iter
        if not function_call_parts:
            return

        if time.perf_counter() - turn_start >= turn_deadline:
            yield "That took too long, ask me again."
            return

        if len(function_call_parts) > config.TOOL_MAX_CALLS_PER_TURN:
            function_call_parts = function_call_parts[:config.TOOL_MAX_CALLS_PER_TURN]

        tool_results = []
        for part in function_call_parts:
            if time.perf_counter() - turn_start >= turn_deadline:
                tool_results.append({"error": "Turn deadline exceeded."})
                continue
            fc = part.get("functionCall") or {}
            t_name = fc.get("name", "")
            t_args = fc.get("args") or {}
            tool_results.append(tools.execute_tool(t_name, t_args))

        if tool_results and all(isinstance(r, dict) and r.get("blocked_inspect") for r in tool_results):
            yield "Not allowed to inspect."
            return

        if time.perf_counter() - turn_start >= turn_deadline:
            yield "That took too long, ask me again."
            return

        response_parts = []
        for part, res in zip(function_call_parts, tool_results):
            fc = part.get("functionCall") or {}
            fn_name = fc.get("name", "")
            fr = {"name": fn_name, "response": {"name": fn_name, "content": res}}
            call_id = part.get("id") or fc.get("id")
            if call_id:
                fr["id"] = call_id
            response_parts.append({"functionResponse": fr})

        contents = list(contents)
        contents.append({"role": "model", "parts": function_call_parts})
        contents.append({"role": "user", "parts": response_parts})

    # Final tool-free wrap-up round after max_tool_rounds
    rem_timeout = max(1.0, min(timeout, turn_deadline - (time.perf_counter() - turn_start)))
    body_final = {"contents": contents, "generationConfig": generation}
    if system:
        body_final["system_instruction"] = {"parts": [{"text": system}]}
    resp2 = requests.post(
        endpoint,
        headers=_gemini_headers(),
        json=body_final,
        timeout=_effective_timeout(rem_timeout),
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



def _normalize_openai_schema(node):
    """Convert Gemini uppercase JSON-schema types to lowercase and allow null on optional args."""
    if isinstance(node, dict):
        out = {}
        required = set(node.get("required") or []) if isinstance(node.get("required"), list) else set()
        for k, v in node.items():
            if k == "type" and isinstance(v, str):
                out[k] = v.lower()
            elif k == "properties" and isinstance(v, dict):
                norm_props = {}
                for pk, pv in v.items():
                    npv = _normalize_openai_schema(pv)
                    if isinstance(npv, dict) and pk not in required and isinstance(npv.get("type"), str):
                        t = npv["type"]
                        if t != "null":
                            npv["type"] = [t, "null"]
                    norm_props[pk] = npv
                out[k] = norm_props
            else:
                out[k] = _normalize_openai_schema(v)
        return out
    if isinstance(node, list):
        return [_normalize_openai_schema(item) for item in node]
    return node


def _compact_description(desc: str, limit: int = 90) -> str:
    first = (desc or "").split(". ")[0].strip()
    return first[:limit]


def _compact_parameters(schema):
    """Normalize schema to OpenAI lowercase and strip verbose per-arg descriptions."""
    norm = _normalize_openai_schema(schema)
    if isinstance(norm, dict) and isinstance(norm.get("properties"), dict):
        for pv in norm["properties"].values():
            if isinstance(pv, dict) and isinstance(pv.get("description"), str):
                short = pv["description"].split("(e.g.")[0].split(". ")[0].strip()
                pv["description"] = short[:45]
    return norm


def _select_tools_for_prompt(prompt: str, history: list | None = None) -> set[str]:
    """Select tightly scoped relevant tools using word-boundary regexes for low TPM."""
    recent_user = " ".join(
        m.get("content", "") for m in (history or [])[-4:] if m.get("role") == "user"
    )
    text = f"{recent_user} {prompt}".lower()

    def has(*words: str) -> bool:
        return bool(re.search(r"\b(?:" + "|".join(words) + r")\b", text))

    selected = {"open_app", "analyze_screen", "web_lookup"}
    if has("time", "date", "today", "tomorrow", "day", "clock", "year"):
        selected.add("get_current_datetime")
    if has("chrome", "gmail", "youtube", "tab", "tabs", "website", "site", "url", "link", "google", "browser", "edge"):
        selected.update({"chrome_tab_control", "window_action", "inspect_window_ui", "click_ui_element"})
    if re.search(r"https?://|\.[a-z]{2,6}(?:/|\b)", text) or has(
        "website", "webpage", "site", "page", "url", "analyze", "analyse", "prompt", "blueprint", "recreate", "clone", "layout", "design"
    ):
        selected.update({"analyze_website", "save_note", "clipboard_assistant"})
        if has("website", "webpage", "analyze", "analyse", "screenshot", "visual", "recreate", "clone"):
            selected.add("analyze_screen")
    if has("website", "webpage", "landing page", "portfolio", "site", "html", "css") and has(
        "build", "create", "generate", "scaffold", "make", "code", "template", "preview"
    ):
        selected.update({"build_website_project", "analyze_website"})
    if has("click", "press", "tap", "type", "search", "whatsapp", "login", "button", "popup", "profile", "profiles", "chat", "message", "focus", "minimize", "maximize", "screen", "seeing", "inspect"):
        selected.update({"inspect_window_ui", "click_ui_element", "type_into_app", "window_action"})
    if has("whatsapp", "call", "dial", "ring", "send", "msg", "dm", "text", "write", "say", "tell"):
        selected.update({"whatsapp_action", "type_into_app", "click_ui_element"})
    if has("antigravity", "cursor", "vscode", "vs code", "agent", "msg box", "message box", "chat box", "write"):
        selected.update({"send_to_ide_agent", "open_folder_in_ide", "type_into_app", "app_hotkey"})
    if has("hotkey", "shortcut", "ctrl", "alt", "escape"):
        selected.add("app_hotkey")
    if has("close", "quit", "exit", "shut"):
        selected.update({"close_app", "list_open_windows"})
    if has("installed", "allowed", "policy", "access"):
        selected.update({"list_installed_apps", "get_access_policy"})
    if has("folder", "folders", "file", "files", "directory", "project", "projects", "ide", "antigravity", "cursor", "vscode", "code", "create", "read", "biggest", "report"):
        selected.update({
            "create_folder", "create_project_file", "list_directory", "read_project_file",
            "analyze_project_folder", "open_folder_in_ide", "search_files", "get_folder_size", "get_biggest_folders",
        })
    if has("battery", "cpu", "ram", "memory", "disk", "storage", "wifi", "internet", "ip", "slow", "briefing", "status", "system", "diagnostics", "running"):
        selected.update({"get_system_status", "get_disk_space", "list_running_apps", "system_diagnostics", "jarvis_briefing"})
    if has("volume", "mute", "unmute", "pause", "play", "song", "music", "track"):
        selected.add("media_volume_control")
    if has("timer", "timers", "remind", "alarm", "minute", "minutes", "second", "seconds", "hour", "hours"):
        selected.update({"set_timer", "list_timers", "cancel_timer"})
    if has("note", "notes"):
        selected.update({"save_note", "list_notes"})
    if has("clipboard", "copied", "copy", "grammar", "summarize"):
        selected.add("clipboard_assistant")
    if has("weather", "temperature", "rain", "forecast"):
        selected.add("get_weather")
    if has("mode", "routine", "coding", "study", "chill"):
        selected.add("run_routine")
    if has("screenshot"):
        selected.add("take_screenshot")

    if len(selected) <= 3:
        selected.update({"open_app", "window_action", "chrome_tab_control", "get_system_status"})
    return selected


def _openai_tool_declarations(filter_names: set[str] | None = None, compact: bool = False) -> list[dict]:
    """Convert the shared tool registry into OpenAI `tools` JSON schemas."""
    decls = tools.get_gemini_declarations() if config.TOOLS_ENABLED else []
    flat = decls[0]["function_declarations"] if decls else []
    out = []
    for d in flat:
        if filter_names is not None and d["name"] not in filter_names:
            continue
        desc = _compact_description(d["description"]) if compact else d["description"]
        params = _compact_parameters(d["parameters"]) if compact else _normalize_openai_schema(d["parameters"])
        out.append({
            "type": "function",
            "function": {
                "name": d["name"],
                "description": desc,
                "parameters": params,
            },
        })
    return out


def _strip_think_tags(chunks_iter):
    """Strip any `<think>...</think>` blocks emitted by reasoning models while streaming."""
    in_think = False
    buf = ""
    for piece in chunks_iter:
        if not piece:
            continue
        buf += piece
        while buf:
            if in_think:
                end_idx = buf.find("</think>")
                if end_idx == -1:
                    buf = buf[-8:] if len(buf) > 8 else buf
                    break
                buf = buf[end_idx + 8:]
                in_think = False
            else:
                start_idx = buf.find("<think>")
                if start_idx == -1:
                    # Keep short tail in case '<think>' splits across chunk boundary
                    safe_len = max(0, len(buf) - 6)
                    if safe_len > 0:
                        yield buf[:safe_len]
                        buf = buf[safe_len:]
                    break
                if start_idx > 0:
                    yield buf[:start_idx]
                buf = buf[start_idx + 7:]
                in_think = True
    if not in_think and buf and "<think>" not in buf:
        yield buf


def _openai_stream_request(url: str, api_key: str, model: str,
                           messages: list[dict], tools_decl: list[dict] | None,
                           max_tokens: int, timeout: float = 30,
                           temperature: float | None = None):
    """POST one streaming chat request; yields parsed SSE chunk dicts."""
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.4 if temperature is None else temperature,
        "stream": True,
    }
    if tools_decl:
        body["tools"] = tools_decl
        body["tool_choice"] = "auto"
    resp = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=body,
        timeout=_effective_timeout(timeout),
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
        yield json.loads(payload)


def _chunk_openai_delta(chunk: dict) -> dict:
    """Extract first choice delta cleanly, raising if inline SSE error or skipping usage chunks."""
    if chunk.get("error"):
        err = chunk["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise RuntimeError(f"OpenAI-compat stream error: {msg}")
    choices = chunk.get("choices") or []
    if not choices:
        return {}
    return choices[0].get("delta") or {}


def _collect_tool_calls(chunks_iter) -> tuple[list[str], list[dict]]:
    """Consume a stream, yielding text pieces and gathering tool_call deltas.

    Returns (text_pieces, tool_calls) where each tool_call is
    {"id", "type", "function": {"name", "arguments"}}.
    """
    texts: list[str] = []
    calls: dict[int, dict] = {}
    for chunk in chunks_iter:
        delta = _chunk_openai_delta(chunk)
        if not delta:
            continue
        piece = delta.get("content") or ""
        if piece:
            texts.append(piece)
        for tc in delta.get("tool_calls") or []:
            idx = tc.get("index", 0)
            slot = calls.setdefault(idx, {
                "id": "", "type": "function",
                "function": {"name": "", "arguments": ""},
            })
            if tc.get("id"):
                slot["id"] = tc["id"]
            fn = tc.get("function") or {}
            if fn.get("name"):
                slot["function"]["name"] += fn["name"]
            if fn.get("arguments"):
                slot["function"]["arguments"] += fn["arguments"]
    ordered = [calls[i] for i in sorted(calls)]
    return list(_strip_think_tags(texts)), ordered


def _chat_openai_compat_stream(
    url: str,
    api_key: str,
    model: str,
    prompt: str,
    history: list | None,
    *,
    is_fallback: bool = False,
    system: str | None = None,
    max_tokens: int = 600,
    temperature: float | None = None,
    enable_tools: bool = True,
    max_tool_rounds: int = 1,
    scope_tools: bool = False,
):
    if enable_tools:
        if scope_tools:
            tools_decl = _openai_tool_declarations(
                filter_names=_select_tools_for_prompt(prompt, history),
                compact=True,
            )
        else:
            tools_decl = _openai_tool_declarations()
    else:
        tools_decl = []
    # Only inject "You have NO tools" when actually running without tools.
    effective_fallback = is_fallback and not bool(tools_decl)
    messages = _build_messages(prompt, history, is_fallback=effective_fallback,
                               system=system)
    turn_start = time.perf_counter()
    turn_deadline = config.TOOL_TURN_DEADLINE
    rounds = max(1, int(max_tool_rounds))

    for round_idx in range(1, rounds + 1):
        rem_budget = turn_deadline - (time.perf_counter() - turn_start)
        if round_idx > 1 and rem_budget <= 0:
            yield "That took too long, ask me again."
            return

        req_timeout = 30 if round_idx == 1 else max(1.0, min(30.0, rem_budget))
        chunks = _openai_stream_request(
            url, api_key, model, messages, tools_decl, max_tokens,
            timeout=req_timeout, temperature=temperature,
        )
        texts, tool_calls = _collect_tool_calls(chunks)

        if not tool_calls:
            yield from texts
            return

        if time.perf_counter() - turn_start >= turn_deadline:
            yield "That took too long, ask me again."
            return
        tool_calls = tool_calls[:config.TOOL_MAX_CALLS_PER_TURN]

        results = []
        for tc in tool_calls:
            if time.perf_counter() - turn_start >= turn_deadline:
                results.append({"error": "Turn deadline exceeded."})
                continue
            fn = tc.get("function") or {}
            try:
                raw_args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                raw_args = {}
            args = {k: v for k, v in raw_args.items() if v is not None} if isinstance(raw_args, dict) else {}
            results.append(tools.execute_tool(fn.get("name", ""), args))

        if results and all(isinstance(r, dict) and r.get("blocked_inspect") for r in results):
            yield "Not allowed to inspect."
            return

        messages.append({
            "role": "assistant",
            "content": "".join(texts) or None,
            "tool_calls": tool_calls,
        })
        for tc, res in zip(tool_calls, results):
            messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id") or "call_0",
                "content": json.dumps(res, ensure_ascii=False),
            })

    # Final tool-free wrap-up round after max_tool_rounds
    rem_timeout = max(1.0, min(30.0, turn_deadline - (time.perf_counter() - turn_start)))
    chunks2 = _openai_stream_request(url, api_key, model, messages, None,
                                     max_tokens, timeout=rem_timeout,
                                     temperature=temperature)
    yield from _strip_think_tags(
        (_chunk_openai_delta(chunk).get("content") or "")
        for chunk in chunks2
    )


_GROQ_COOLDOWN: dict[str, float] = {}


def _chat_groq_stream(prompt: str, history: list | None,
                      is_fallback: bool = False,
                      system: str | None = None,
                      max_tokens: int = 600,
                      temperature: float | None = None,
                      enable_tools: bool = True,
                      max_tool_rounds: int = 1):
    is_live = not bool(os.getenv("PYTEST_CURRENT_TEST"))
    now = time.monotonic()
    candidates = [GROQ_MODEL]
    if is_live:
        for alt in GROQ_FALLBACK_MODELS:
            if alt not in candidates:
                candidates.append(alt)
        active = [m for m in candidates if _GROQ_COOLDOWN.get(m, 0.0) <= now]
        if active:
            candidates = active

    last_exc: Exception | None = None
    for idx, candidate in enumerate(candidates):
        produced = False
        try:
            for piece in _chat_openai_compat_stream(
                GROQ_URL,
                GROQ_API_KEY,
                candidate,
                prompt,
                history,
                is_fallback=is_fallback,
                system=system,
                max_tokens=max_tokens,
                temperature=temperature,
                enable_tools=enable_tools,
                max_tool_rounds=max_tool_rounds,
                scope_tools=is_live,
            ):
                if piece:
                    produced = True
                    yield piece
            if produced:
                local_meta = getattr(_LOCAL, "last_answer", None)
                if local_meta is not None:
                    _update_last_answer(local_meta, model=candidate)
                return
        except Exception as exc:
            last_exc = exc
            if is_live and _status_code(exc) == 429:
                _GROQ_COOLDOWN[candidate] = time.monotonic() + 90.0
            if produced or idx == len(candidates) - 1:
                raise
            continue
    if last_exc is not None:
        raise last_exc


def _chat_openai_stream(prompt: str, history: list | None,
                        is_fallback: bool = False,
                        system: str | None = None,
                        max_tokens: int = 600,
                        temperature: float | None = None,
                        enable_tools: bool = True,
                        max_tool_rounds: int = 1):
    yield from _chat_openai_compat_stream(
        OPENAI_URL,
        OPENAI_API_KEY,
        OPENAI_MODEL,
        prompt,
        history,
        is_fallback=is_fallback,
        system=system,
        max_tokens=max_tokens,
        temperature=temperature,
        enable_tools=enable_tools,
        max_tool_rounds=max_tool_rounds,
    )


def _chat_qwen_stream(prompt: str, history: list | None,
                      is_fallback: bool = False,
                      system: str | None = None,
                      max_tokens: int = 600,
                      temperature: float | None = None,
                      enable_tools: bool = True,
                      max_tool_rounds: int = 1):
    yield from _chat_openai_compat_stream(
        DASHSCOPE_URL,
        DASHSCOPE_API_KEY,
        QWEN_MODEL,
        prompt,
        history,
        is_fallback=is_fallback,
        system=system,
        max_tokens=max_tokens,
        temperature=temperature,
        enable_tools=enable_tools,
        max_tool_rounds=max_tool_rounds,
    )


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
    """Strip API keys and bearer credentials out of anything we are about to print or log."""
    if not text:
        return text
    for secret in (GEMINI_API_KEY, GROQ_API_KEY, OPENAI_API_KEY, DASHSCOPE_API_KEY):
        if secret:
            text = text.replace(secret, "<redacted>")
    text = re.sub(r"(key=)[^&\s'\"]+", r"\1<redacted>", text)
    text = re.sub(r"(bearer\s+)[A-Za-z0-9._-]+", r"\1<redacted>", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?:AIza[0-9A-Za-z_-]{16,}|(?:sk|gsk|ghp)-[0-9A-Za-z_-]{12,})\b",
        "<redacted>",
        text,
    )
    return re.sub(r"(x-goog-api-key['\"]?\s*[:=]\s*['\"]?)[^'\"\s,}]+",
                  r"\1<redacted>", text, flags=re.IGNORECASE)


def ask_vision(prompt: str, png_bytes: bytes, *, system: str | None = None,
               timeout: float = 18) -> str:
    """Answer one question about an in-memory PNG screenshot using Gemini multimodal."""
    if not GEMINI_API_KEY:
        return "Screen vision needs GEMINI_API_KEY configured."
    import base64
    b64 = base64.b64encode(png_bytes).decode("ascii")
    sys_text = system or (
        SYSTEM_PROMPT
        + " Inspect all visible text, questions, UI controls, code, errors, and page content in the user's screenshot carefully. "
        "Answer their question or doubt directly, accurately, and clearly like a smart friend and tutor (similar to ChatGPT or Claude)."
    )
    payload = {
        "system_instruction": {"parts": [{"text": sys_text}]},
        "contents": [{
            "role": "user",
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "image/png", "data": b64}},
            ],
        }],
        "generationConfig": {"maxOutputTokens": 900, "temperature": 0.25},
    }
    candidates = gemini_models()
    if not GEMINI_MODELS.strip():
        candidates = list(dict.fromkeys([GEMINI_MODEL, "gemini-3-flash-preview"]))

    last_err = "Vision request failed."
    for model in candidates:
        try:
            resp = requests.post(
                f"{GEMINI_URL}/{model}:generateContent",
                headers=_gemini_headers(),
                json=payload,
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
            if text:
                LAST_ANSWER.update(backend="gemini", model=model)
                return text
        except Exception as exc:
            last_err = _redact(f"{type(exc).__name__}: {exc}")
            continue
    return f"I couldn't inspect the screen right now: {last_err}"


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
    # Order: Gemini -> Groq -> OpenAI -> Qwen -> Ollama -> built-in.
    if GEMINI_API_KEY:
        _backend = "gemini"
    elif GROQ_API_KEY:
        _backend = "groq"
    elif OPENAI_API_KEY:
        _backend = "openai"
    elif DASHSCOPE_API_KEY:
        _backend = "qwen"
    elif _check_ollama():
        _backend = "ollama"
    else:
        _backend = "builtin"
    return _backend


def ask(prompt: str, history: list | None = None, *,
        system: str | None = None,
        max_tokens: int | None = None,
        enable_tools: bool = True,
        models: list[str] | None = None,
        temperature: float | None = None,
        primary: str | None = None,
        raise_on_failure: bool = False,
        max_tool_rounds: int = 1) -> str:
    """Route a question to the best available backend.

    `history` is a list of {"role": "user"|"assistant", "content": str}
    messages (last MAX_HISTORY_TURNS exchanges are sent to the LLM).
    """
    return "".join(ask_stream(
        prompt, history,
        system=system, max_tokens=max_tokens, enable_tools=enable_tools,
        models=models, temperature=temperature, primary=primary,
        raise_on_failure=raise_on_failure,
        max_tool_rounds=max_tool_rounds,
    ))


def gemini_models() -> list[str]:
    """Models to try, in order: GEMINI_MODELS if set, else GEMINI_MODEL."""
    configured = [m.strip() for m in GEMINI_MODELS.split(",") if m.strip()]
    return configured or [GEMINI_MODEL]


def _status_code(exc: Exception) -> int | None:
    """HTTP status behind a requests error, if there is one."""
    return getattr(getattr(exc, "response", None), "status_code", None)


def _retryable(exc: Exception) -> bool:
    if _status_code(exc) in RETRYABLE_STATUS:
        return True
    return isinstance(
        exc,
        (requests.Timeout, requests.ConnectionError, TimeoutError, ConnectionError),
    )


def _buffer_non_empty_stream(chunks_iter):
    """Buffer leading whitespace until non-whitespace text arrives so blank streams fail cleanly."""
    leading_ws: list[str] = []
    started = False
    for piece in chunks_iter:
        if not piece:
            continue
        if not started:
            if piece.strip():
                started = True
                if leading_ws:
                    yield "".join(leading_ws) + piece
                    leading_ws.clear()
                else:
                    yield piece
            else:
                leading_ws.append(piece)
        else:
            yield piece


class AllModelsFailed(RuntimeError):
    """Every configured Gemini model refused; reasons are in .failures."""

    def __init__(self, failures: list[str]):
        self.failures = list(failures)
        super().__init__("; ".join(failures) or "no Gemini model configured")


def _stream_gemini(prompt: str, history: list | None, *,
                   system: str | None = None,
                   max_tokens: int | None = None,
                   enable_tools: bool = True,
                   models: list[str] | None = None,
                   temperature: float | None = None,
                   max_tool_rounds: int = 1):
    """Yield text from the first Gemini model that answers.

    Each model gets one retry after a transient failure, then the next model in
    GEMINI_MODELS is tried. Raises AllModelsFailed when none of them work.
    """
    extra: dict = {}
    if system is not None:
        extra["system"] = system
    if max_tokens is not None:
        extra["max_tokens"] = max_tokens
    if not enable_tools:
        extra["enable_tools"] = False
    if temperature is not None:
        extra["temperature"] = temperature
    if max_tool_rounds > 1:
        extra["max_tool_rounds"] = max_tool_rounds

    candidates = list(models) if models else gemini_models()
    failures = []
    local_meta = getattr(_LOCAL, "last_answer", None)
    is_live = not bool(os.getenv("PYTEST_CURRENT_TEST"))
    for model in candidates:
        for attempt in (1, 2):
            started = False
            try:
                for piece in _buffer_non_empty_stream(
                    _chat_gemini_stream(prompt, history, model=model, **extra)
                ):
                    started = True
                    yield piece
            except Exception as exc:
                failures.append(
                    _redact(f"{model}: {type(exc).__name__}: {exc}").strip())
                _update_last_answer(local_meta, failed=list(failures))
                if started:
                    _update_last_answer(local_meta, backend="gemini", model=model, partial=True)
                    return
                code = _status_code(exc)
                # On live 429 or timeout, skip sleeping and immediately try next model/provider.
                skip_live_retry = is_live and (code == 429 or isinstance(exc, (requests.Timeout, TimeoutError)))
                if attempt == 1 and _retryable(exc) and not skip_live_retry:
                    next_retries = int(LAST_ANSWER.get("retries", 0)) + 1
                    _update_last_answer(local_meta, retries=next_retries)
                    print(f"[brain] {model} busy ({code or type(exc).__name__}), "
                          f"retrying in {GEMINI_RETRY_DELAY:.1f}s", flush=True)
                    _sleep(GEMINI_RETRY_DELAY)
                    continue
                break
            else:
                if started:
                    _update_last_answer(local_meta, backend="gemini", model=model)
                    return
                failures.append(f"{model}: empty reply")
                _update_last_answer(local_meta, failed=list(failures))
                break
    raise AllModelsFailed(failures)


def _stream_from(backend: str, factory, errors: list[str],
                 model: str | None = None,
                 retryable_once: bool = False):
    """Yield one backend's stream, recording failure and retrying transient errors once if configured."""
    local_meta = getattr(_LOCAL, "last_answer", None)
    attempts = (1, 2) if retryable_once else (1,)
    is_live = not bool(os.getenv("PYTEST_CURRENT_TEST"))
    for attempt in attempts:
        produced = False
        if local_meta is not None:
            _update_last_answer(local_meta, model=None)
        try:
            for piece in _buffer_non_empty_stream(factory()):
                produced = True
                yield piece
        except Exception as exc:
            errors.append(_redact(f"{backend}: {type(exc).__name__}: {exc}"))
            if produced:
                updates: dict = {"backend": backend, "partial": True}
                resolved_model = (local_meta or {}).get("model") or model
                if resolved_model:
                    updates["model"] = resolved_model
                _update_last_answer(local_meta, **updates)
                return
            skip_live_retry = is_live and _status_code(exc) == 429
            if attempt == 1 and retryable_once and _retryable(exc) and not skip_live_retry:
                next_retries = int(LAST_ANSWER.get("retries", 0)) + 1
                _update_last_answer(local_meta, retries=next_retries)
                _sleep(GEMINI_RETRY_DELAY)
                continue
            return
        if produced:
            updates = {"backend": backend}
            resolved_model = (local_meta or {}).get("model") or model
            if resolved_model:
                updates["model"] = resolved_model
            _update_last_answer(local_meta, **updates)
            return
        errors.append(f"{backend}: empty reply")
        return


def _ollama_available() -> bool:
    return _backend == "ollama" or _check_ollama()


def ask_stream(prompt: str, history: list | None = None, *,
               system: str | None = None,
               max_tokens: int | None = None,
               enable_tools: bool = True,
               models: list[str] | None = None,
               temperature: float | None = None,
               primary: str | None = None,
               raise_on_failure: bool = False,
               max_tool_rounds: int = 1):
    """Yield reply text chunks as they arrive (for sentence-by-sentence TTS).

    Walks the chain on failure with predictable retries and clean fallback.
    When `raise_on_failure=True`, raises AllProvidersFailedError if every real
    provider fails instead of returning canned offline text.
    """
    local_meta = _reset_last_answer()
    errors: list[str] = []

    gemini_extra: dict = {}
    if system is not None:
        gemini_extra["system"] = system
    if max_tokens is not None:
        gemini_extra["max_tokens"] = max_tokens
    if not enable_tools:
        gemini_extra["enable_tools"] = False
    if models is not None:
        gemini_extra["models"] = models
    if temperature is not None:
        gemini_extra["temperature"] = temperature
    if max_tool_rounds > 1:
        gemini_extra["max_tool_rounds"] = max_tool_rounds

    fallback_extra: dict = {}
    if system is not None:
        fallback_extra["system"] = system
    if max_tokens is not None:
        fallback_extra["max_tokens"] = max_tokens
    if not enable_tools:
        fallback_extra["enable_tools"] = False
    if temperature is not None:
        fallback_extra["temperature"] = temperature
    if max_tool_rounds > 1:
        fallback_extra["max_tool_rounds"] = max_tool_rounds

    ollama_extra: dict = {}
    if system is not None:
        ollama_extra["system"] = system
    if max_tokens is not None:
        ollama_extra["max_tokens"] = max_tokens

    primary_choice = ((primary if primary is not None else BRAIN_PRIMARY) or "auto").strip().lower()
    if primary_choice == "groq":
        order = ("groq", "gemini", "openai", "qwen", "ollama")
    elif primary_choice == "openai":
        order = ("openai", "gemini", "groq", "qwen", "ollama")
    elif primary_choice == "gemini":
        order = ("gemini", "groq", "openai", "qwen", "ollama")
    else:
        order = ("gemini", "groq", "openai", "qwen", "ollama")

    fallback_spoken = False
    for name in order:
        is_fallback = bool(errors)
        if name == "gemini" and GEMINI_API_KEY:
            produced = False
            for piece in _stream_from(
                    "gemini",
                    lambda: _stream_gemini(prompt, history, **gemini_extra),
                    errors):
                if is_fallback and not fallback_spoken and system is None:
                    yield FALLBACK_SPOKEN_ALERT
                    fallback_spoken = True
                produced = True
                yield piece
            if produced:
                return
        elif name == "groq" and GROQ_API_KEY:
            produced = False
            for piece in _stream_from(
                    "groq",
                    lambda: _chat_groq_stream(prompt, history, is_fallback=is_fallback, **fallback_extra),
                    errors,
                    model=GROQ_MODEL,
                    retryable_once=True):
                if is_fallback and not fallback_spoken and system is None:
                    yield FALLBACK_SPOKEN_ALERT
                    fallback_spoken = True
                produced = True
                yield piece
            if produced:
                return
        elif name == "openai" and OPENAI_API_KEY:
            produced = False
            for piece in _stream_from(
                    "openai",
                    lambda: _chat_openai_stream(prompt, history, is_fallback=is_fallback, **fallback_extra),
                    errors,
                    model=OPENAI_MODEL,
                    retryable_once=True):
                if is_fallback and not fallback_spoken and system is None:
                    yield FALLBACK_SPOKEN_ALERT
                    fallback_spoken = True
                produced = True
                yield piece
            if produced:
                return
        elif name == "qwen" and DASHSCOPE_API_KEY:
            produced = False
            for piece in _stream_from(
                    "qwen",
                    lambda: _chat_qwen_stream(prompt, history, is_fallback=is_fallback, **fallback_extra),
                    errors,
                    model=QWEN_MODEL,
                    retryable_once=True):
                if is_fallback and not fallback_spoken and system is None:
                    yield FALLBACK_SPOKEN_ALERT
                    fallback_spoken = True
                produced = True
                yield piece
            if produced:
                return
        elif name == "ollama" and _ollama_available():
            produced = False
            for piece in _stream_from(
                    "ollama",
                    lambda: _chat_ollama_stream(prompt, history, is_fallback=is_fallback, **ollama_extra),
                    errors,
                    model=OLLAMA_MODEL):
                if is_fallback and not fallback_spoken and system is None:
                    yield FALLBACK_SPOKEN_ALERT
                    fallback_spoken = True
                produced = True
                yield piece
            if produced:
                return

    is_fallback = bool(errors)
    if raise_on_failure:
        _update_last_answer(local_meta, backend="failed", failed=errors)
        raise AllProvidersFailedError(errors)

    _update_last_answer(local_meta, backend="builtin", failed=errors)
    if is_fallback and not fallback_spoken and system is None:
        yield FALLBACK_SPOKEN_ALERT
    yield _fallback(prompt)


def get_provider_diagnostics() -> dict:
    """Return non-secret provider configuration and last answer failure diagnostics."""
    configured = []
    if GEMINI_API_KEY:
        configured.append("gemini")
    if GROQ_API_KEY:
        configured.append("groq")
    if OPENAI_API_KEY:
        configured.append("openai")
    if DASHSCOPE_API_KEY:
        configured.append("qwen")
    if _ollama_available():
        configured.append("ollama")
    with _LAST_LOCK:
        snapshot = {
            "backend": LAST_ANSWER.get("backend"),
            "model": LAST_ANSWER.get("model"),
            "retries": LAST_ANSWER.get("retries", 0),
            "partial": bool(LAST_ANSWER.get("partial", False)),
            "failed": [_redact(str(e)) for e in (LAST_ANSWER.get("failed") or [])],
        }
    return {
        "primary_configured": BRAIN_PRIMARY,
        "configured_providers": configured,
        "gemini_models": gemini_models(),
        "last_answer": snapshot,
    }


def backend_name() -> str:
    """Name the backend that answered the last turn (or the one that would)."""
    with _LAST_LOCK:
        backend = LAST_ANSWER.get("backend")
        model = LAST_ANSWER.get("model")
    if backend == "gemini":
        return f"Gemini ({model or GEMINI_MODEL})"
    if backend == "groq":
        return f"Groq ({GROQ_MODEL})"
    if backend == "openai":
        return f"OpenAI ({OPENAI_MODEL})"
    if backend == "qwen":
        return f"Qwen ({QWEN_MODEL})"
    if backend == "ollama":
        return f"Ollama ({OLLAMA_MODEL})"
    if backend == "builtin":
        return "built-in"
    names = {
        "gemini": f"Gemini ({GEMINI_MODEL})",
        "groq": "Groq API",
        "openai": f"OpenAI ({OPENAI_MODEL})",
        "qwen": f"Qwen ({QWEN_MODEL})",
        "ollama": "Ollama (local)",
        "builtin": "built-in",
    }
    return names.get(detect_backend(), "built-in")
