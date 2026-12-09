"""Alfred backend — FastAPI app.

Exposes the Alfred AI brain (brain.py) over HTTP for the Android app with
conversation persistence, tiered long-term memory, read-only live web info,
and structured Android action intents.
Desktop-only modules (jarvis.py, mic, TTS, laptop tools) are never imported here.
"""
from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
import inspect
import json
import logging
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any
import uuid

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

# Repo root on sys.path so `import brain` works when running from backend/.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import actions, config, db, multimodal, web_info  # noqa: E402

import brain  # noqa: E402  (env must be set first — see app.config)
import intelligence  # noqa: E402

logger = logging.getLogger("alfred.backend")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    yield


app = FastAPI(title="Alfred Backend", version="0.3.0", lifespan=lifespan)

# LAN dev: allow the RN dev client / any local origin. Tighten for cloud later.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- auth ----------

def require_token(authorization: str | None = Header(default=None)) -> None:
    """If ALFRED_TOKEN is configured, require `Authorization: Bearer <token>`."""
    if not config.ALFRED_TOKEN:
        return
    expected = f"Bearer {config.ALFRED_TOKEN}"
    if authorization != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing token")


# ---------- schemas ----------

class ClientContext(BaseModel):
    installed_apps: list[str] = Field(default_factory=list, max_length=64)
    device_model: str | None = Field(default=None, max_length=64)


class AttachmentItem(BaseModel):
    kind: str = Field(default="image", max_length=24)
    name: str = Field(default="attachment", max_length=120)
    mime_type: str = Field(default="image/jpeg", max_length=64)
    data_base64: str | None = Field(default=None, max_length=6_000_000)
    text_content: str | None = Field(default=None, max_length=80_000)


class HistoryTurnItem(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=12_000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=config.MAX_MESSAGE_CHARS)
    session_id: str | None = Field(default=None, max_length=64)
    language: str | None = Field(default=None, max_length=16)
    client_context: ClientContext | None = Field(default=None)
    mode: str = Field(default="auto", max_length=16)
    web_search: str = Field(default="auto", max_length=16)
    temporary: bool = Field(default=False)
    regenerate: bool = Field(default=False)
    attachments: list[AttachmentItem] = Field(default_factory=list, max_length=3)
    client_history: list[HistoryTurnItem] | None = Field(default=None, max_length=24)


class SessionUpdateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=80)
    pinned: bool | None = Field(default=None)
    mode: str | None = Field(default=None, max_length=16)


class CustomInstructionsRequest(BaseModel):
    about_user: str = Field(default="", max_length=1200)
    response_style: str = Field(default="", max_length=1200)


class MemoryCreate(BaseModel):
    fact: str = Field(min_length=1, max_length=1000)
    category: str = Field(default="general", max_length=64)


class MemoryUpdate(BaseModel):
    fact: str = Field(min_length=1, max_length=1000)
    category: str | None = Field(default=None, max_length=64)


class TtsRequest(BaseModel):
    text: str = Field(min_length=1, max_length=3500)
    language: str = Field(default="en", max_length=16)
    rate: float = Field(default=1.0, ge=0.75, le=1.5)
    voice: str | None = Field(default=None, max_length=64)


class SourceItem(BaseModel):
    title: str
    url: str
    domain: str = ""


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    backend: str | None = None
    action: dict[str, Any] | None = None
    pending_action: dict[str, Any] | None = None
    sources: list[SourceItem] = Field(default_factory=list)
    title: str | None = None
    thinking: str | None = None
    thinking_seconds: float | None = None
    memory_saved: dict[str, Any] | None = None


# ---------- helpers ----------

def _history_for(session_id: str) -> list[dict]:
    history = db.get_history(session_id)
    return history[-config.HISTORY_TURNS:]


def _installed_apps_for(req: ChatRequest) -> list[str] | None:
    if req.client_context and req.client_context.installed_apps:
        return list(req.client_context.installed_apps)
    return None


def _build_prompt_context(
    req: ChatRequest,
    session_id: str,
    *,
    live_context_note: str | None = None,
) -> tuple[list[dict], str, list[str] | None, dict[str, Any] | None]:
    if req.temporary:
        history = [
            {"role": item.role, "content": item.content}
            for item in (req.client_history or [])
            if item.content.strip()
        ][-config.HISTORY_TURNS:]
        pending_action = None
    else:
        history = _history_for(session_id)
        # history already includes the just-saved user message as last entry.
        history = history[:-1]
        pending_action = db.get_pending_action(session_id)

    installed_apps = _installed_apps_for(req)
    memories = db.list_memories(limit=100)
    custom_instructions = db.get_custom_instructions()
    system_prompt = actions.build_mobile_system_prompt(
        language=req.language or "en",
        installed_apps=installed_apps,
        pending_action=pending_action,
        memories=memories,
        user_message=req.message,
        live_context_note=live_context_note,
        custom_instructions=custom_instructions,
        mode=req.mode,
    )
    return history, system_prompt, installed_apps, pending_action


def _effective_max_tokens(mode: str) -> int:
    if mode == "fast":
        return min(config.MOBILE_MAX_TOKENS, 900)
    if mode == "deep":
        return max(config.MOBILE_MAX_TOKENS, 6144)
    return config.MOBILE_MAX_TOKENS


def _brain_kwargs(fn, system_prompt: str, *, mode: str = "auto") -> tuple[bool, dict[str, Any]]:
    sig = inspect.signature(fn)
    if "system" not in sig.parameters:
        return False, {}
    kwargs: dict[str, Any] = {
        "system": system_prompt,
        "max_tokens": _effective_max_tokens(mode),
        "enable_tools": False,
    }
    if "models" in sig.parameters:
        kwargs["models"] = config.MOBILE_GEMINI_MODELS
    if "temperature" in sig.parameters:
        kwargs["temperature"] = 0.2 if mode == "deep" else 0.3
    if config.MOBILE_BRAIN_PRIMARY and "primary" in sig.parameters:
        kwargs["primary"] = config.MOBILE_BRAIN_PRIMARY
    if "raise_on_failure" in sig.parameters:
        kwargs["raise_on_failure"] = True
    return True, kwargs


def _call_brain_ask(
    prompt: str,
    history: list[dict],
    system_prompt: str,
    *,
    mode: str = "auto",
    binary_parts: list[dict[str, str]] | None = None,
) -> str:
    if binary_parts:
        return multimodal.ask_with_attachments(
            prompt,
            history,
            system_prompt,
            binary_parts,
            max_tokens=_effective_max_tokens(mode),
            temperature=0.2 if mode == "deep" else 0.3,
            models=config.MOBILE_GEMINI_MODELS,
        )
    has_sys, kwargs = _brain_kwargs(brain.ask, system_prompt, mode=mode)
    if has_sys:
        return brain.ask(prompt, history, **kwargs)
    return brain.ask(prompt, history)


def _call_brain_stream(
    prompt: str,
    history: list[dict],
    system_prompt: str,
    *,
    mode: str = "auto",
    binary_parts: list[dict[str, str]] | None = None,
):
    if binary_parts:
        return multimodal.stream_with_attachments(
            prompt,
            history,
            system_prompt,
            binary_parts,
            max_tokens=_effective_max_tokens(mode),
            temperature=0.2 if mode == "deep" else 0.3,
            models=config.MOBILE_GEMINI_MODELS,
        )
    has_sys, kwargs = _brain_kwargs(brain.ask_stream, system_prompt, mode=mode)
    if has_sys:
        return brain.ask_stream(prompt, history, **kwargs)
    return brain.ask_stream(prompt, history)


async def _maybe_live_note(
    message: str,
    *,
    web_search: str = "auto",
) -> tuple[str | None, list[dict[str, str]]]:
    clean_ws = (web_search or "auto").strip().lower()
    if clean_ws == "off":
        return None, []
    force = clean_ws == "on"
    kind, _target = intelligence.classify_live_query(message)
    if not kind and not force:
        return None, []
    try:
        note, meta = await asyncio.to_thread(
            web_info.gather_live_context_note,
            message,
            force_web_search=force,
        )
        sources = list((meta or {}).get("sources") or [])
        return note, sources
    except Exception:
        return None, []


def _format_persisted_user_message(clean_msg: str, attachments: list[AttachmentItem]) -> str:
    if not attachments:
        return clean_msg
    names = ", ".join((a.name or a.kind or "attachment").strip() for a in attachments[:3])
    return f"[Attached: {names}]\n{clean_msg}"


def _maybe_auto_save_memory(clean_msg: str, *, temporary: bool) -> dict[str, Any] | None:
    if temporary:
        return None
    candidate = multimodal.extract_explicit_auto_memory(clean_msg)
    if not candidate:
        return None
    cat, fact = candidate
    try:
        mid = db.add_memory(cat, fact)
        return {"id": mid, "category": cat, "fact": fact}
    except Exception:
        return None


# ---------- routes ----------

@app.get("/api/v1/health")
def health(_: None = Depends(require_token)) -> dict:
    diag_fn = getattr(brain, "get_provider_diagnostics", None)
    diag = diag_fn() if callable(diag_fn) else {}
    return {
        "status": "ok",
        "service": "alfred-backend",
        "primary_provider": config.MOBILE_BRAIN_PRIMARY or getattr(brain, "BRAIN_PRIMARY", "auto"),
        "tools_enabled": bool(config.TOOLS_ENABLED),
        "providers": diag.get("configured_providers", []),
    }


@app.get("/api/v1/diagnostics", dependencies=[Depends(require_token)])
def diagnostics() -> dict:
    diag_fn = getattr(brain, "get_provider_diagnostics", None)
    return diag_fn() if callable(diag_fn) else {"last_answer": getattr(brain, "LAST_ANSWER", {})}


@app.post("/api/v1/chat", response_model=ChatResponse,
          dependencies=[Depends(require_token)])
async def chat(req: ChatRequest) -> ChatResponse:
    clean_msg = req.message.strip()
    if not clean_msg:
        raise HTTPException(status_code=422, detail="Message cannot be empty or whitespace only")

    try:
        doc_prefix, binary_parts = multimodal.build_text_attachment_context(
            [a.model_dump() for a in req.attachments]
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    effective_prompt = f"{doc_prefix}\n\n{clean_msg}" if doc_prefix else clean_msg
    session_id = req.session_id or uuid.uuid4().hex[:12]
    clean_mode = req.mode if req.mode in ("auto", "fast", "deep") else "auto"
    session_meta: dict[str, Any] | None = None

    try:
        if not req.temporary:
            if req.regenerate:
                db.rewind_last_turn(session_id, clean_msg)
            persisted_user = _format_persisted_user_message(clean_msg, req.attachments)
            db.save_message(session_id, "user", persisted_user)
            session_meta = db.touch_session(session_id, title_hint=clean_msg, mode=clean_mode)
        live_note, sources = await _maybe_live_note(clean_msg, web_search=req.web_search)
        history, system_prompt, installed_apps, prev_pending = _build_prompt_context(
            req, session_id, live_context_note=live_note
        )
    except sqlite3.Error as exc:
        logger.warning("SQLite error before chat turn: %s", exc)
        raise HTTPException(status_code=503, detail="Conversation storage unavailable") from exc

    t0 = time.monotonic()
    try:
        raw_reply = await asyncio.wait_for(
            asyncio.to_thread(
                _call_brain_ask,
                effective_prompt,
                history,
                system_prompt,
                mode=clean_mode,
                binary_parts=binary_parts or None,
            ),
            timeout=config.CHAT_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        logger.warning("Chat turn timed out after %.1fs", config.CHAT_TIMEOUT_SECONDS)
        raise HTTPException(status_code=504, detail="AI backend timed out")
    except Exception as exc:
        logger.warning("AI provider failure in /chat: %s", brain._redact(str(exc)))
        raise HTTPException(
            status_code=502,
            detail="AI providers are unavailable right now. Please try again in a moment.",
        ) from exc

    parsed = actions.parse_and_validate_turn(
        raw_reply,
        installed_apps=installed_apps,
        prev_pending=prev_pending,
        user_message=clean_msg,
    )
    reply = (parsed["reply"] or "").strip()
    if not reply:
        raise HTTPException(status_code=502, detail="AI provider returned an empty response")

    action = parsed["action"]
    pending_action = parsed["pending_action"]
    thought_summary = parsed.get("thought_summary")
    elapsed = round(time.monotonic() - t0, 1) if (clean_mode == "deep" or thought_summary) else None
    memory_saved = _maybe_auto_save_memory(clean_msg, temporary=req.temporary)

    if not req.temporary:
        try:
            db.save_message(session_id, "assistant", reply)
            db.set_pending_action(session_id, pending_action)
            db.touch_session(session_id, mode=clean_mode)
        except sqlite3.Error as exc:
            logger.warning("SQLite write warning after reply: %s", exc)

    return ChatResponse(
        session_id=session_id,
        reply=reply,
        backend=brain.backend_name(),
        action=action,
        pending_action=pending_action,
        sources=[SourceItem(**s) for s in sources],
        title=(session_meta or {}).get("title"),
        thinking=thought_summary,
        thinking_seconds=elapsed,
        memory_saved=memory_saved,
    )


@app.post("/api/v1/chat/stream", dependencies=[Depends(require_token)])
async def chat_stream(req: ChatRequest):
    """Server-Sent Events: clean text token chunks, optional action, then `done`."""
    clean_msg = req.message.strip()
    if not clean_msg:
        raise HTTPException(status_code=422, detail="Message cannot be empty or whitespace only")

    try:
        doc_prefix, binary_parts = multimodal.build_text_attachment_context(
            [a.model_dump() for a in req.attachments]
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    effective_prompt = f"{doc_prefix}\n\n{clean_msg}" if doc_prefix else clean_msg
    session_id = req.session_id or uuid.uuid4().hex[:12]
    clean_mode = req.mode if req.mode in ("auto", "fast", "deep") else "auto"
    session_meta: dict[str, Any] | None = None

    try:
        if not req.temporary:
            if req.regenerate:
                db.rewind_last_turn(session_id, clean_msg)
            persisted_user = _format_persisted_user_message(clean_msg, req.attachments)
            db.save_message(session_id, "user", persisted_user)
            session_meta = db.touch_session(session_id, title_hint=clean_msg, mode=clean_mode)
        live_note, sources = await _maybe_live_note(clean_msg, web_search=req.web_search)
        history, system_prompt, installed_apps, prev_pending = _build_prompt_context(
            req, session_id, live_context_note=live_note
        )
    except sqlite3.Error as exc:
        logger.warning("SQLite error before chat stream: %s", exc)
        raise HTTPException(status_code=503, detail="Conversation storage unavailable") from exc

    async def event_gen():
        raw_full = []
        emitted_len = 0
        t0 = time.monotonic()
        try:
            loop = asyncio.get_running_loop()
            gen = _call_brain_stream(
                effective_prompt,
                history,
                system_prompt,
                mode=clean_mode,
                binary_parts=binary_parts or None,
            )
            sentinel = object()

            def _next():
                try:
                    return next(gen)
                except StopIteration:
                    return sentinel

            while True:
                piece = await asyncio.wait_for(
                    loop.run_in_executor(None, _next),
                    timeout=config.CHAT_TIMEOUT_SECONDS,
                )
                if piece is sentinel:
                    break
                raw_full.append(piece)
                joined = "".join(raw_full)
                is_json, extracted = actions.extract_reply_stream_text(joined)
                if not is_json:
                    yield f"data: {json.dumps({'type': 'token', 'text': piece})}\n\n"
                else:
                    if len(extracted) > emitted_len:
                        delta = extracted[emitted_len:]
                        emitted_len = len(extracted)
                        yield f"data: {json.dumps({'type': 'token', 'text': delta})}\n\n"
        except asyncio.TimeoutError:
            yield f"data: {json.dumps({'type': 'error', 'detail': 'AI backend timed out'})}\n\n"
            return
        except Exception as exc:
            logger.warning("AI provider failure in /chat/stream: %s", brain._redact(str(exc)))
            yield f"data: {json.dumps({'type': 'error', 'detail': 'AI providers unavailable'})}\n\n"
            return

        parsed = actions.parse_and_validate_turn(
            "".join(raw_full),
            installed_apps=installed_apps,
            prev_pending=prev_pending,
            user_message=clean_msg,
        )
        reply = (parsed["reply"] or "").strip()
        if not reply:
            yield f"data: {json.dumps({'type': 'error', 'detail': 'AI provider returned an empty response'})}\n\n"
            return

        action = parsed["action"]
        pending_action = parsed["pending_action"]
        thought_summary = parsed.get("thought_summary")
        elapsed = round(time.monotonic() - t0, 1) if (clean_mode == "deep" or thought_summary) else None
        memory_saved = _maybe_auto_save_memory(clean_msg, temporary=req.temporary)

        if emitted_len == 0 and "".join(raw_full).lstrip().startswith("{") and reply:
            yield f"data: {json.dumps({'type': 'token', 'text': reply})}\n\n"

        if not req.temporary:
            try:
                db.save_message(session_id, "assistant", reply)
                db.set_pending_action(session_id, pending_action)
                db.touch_session(session_id, mode=clean_mode)
            except sqlite3.Error as exc:
                logger.warning("SQLite write warning after stream: %s", exc)

        if action:
            yield f"data: {json.dumps({'type': 'action', 'action': action})}\n\n"

        done = {
            "type": "done",
            "session_id": session_id,
            "backend": brain.backend_name(),
            "action": action,
            "pending_action": pending_action,
            "sources": sources,
            "title": (session_meta or {}).get("title"),
            "thinking": thought_summary,
            "thinking_seconds": elapsed,
            "memory_saved": memory_saved,
        }
        yield f"data: {json.dumps(done)}\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/v1/sessions", dependencies=[Depends(require_token)])
def list_chat_sessions(q: str = Query(default="", max_length=120)) -> dict:
    try:
        return {"sessions": db.list_sessions(query=q)}
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Database error listing sessions") from exc


@app.patch("/api/v1/sessions/{session_id}", dependencies=[Depends(require_token)])
def update_chat_session(session_id: str, req: SessionUpdateRequest) -> dict:
    try:
        updated = db.update_session(
            session_id,
            title=req.title,
            pinned=req.pinned,
            mode=req.mode,
        )
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Database error updating session") from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Session not found")
    return updated


@app.delete("/api/v1/sessions/{session_id}", dependencies=[Depends(require_token)])
def delete_chat_session(session_id: str) -> dict:
    try:
        return {"cleared": db.clear_session(session_id), "session_id": session_id}
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Database error deleting session") from exc


@app.get("/api/v1/profile", dependencies=[Depends(require_token)])
def get_profile() -> dict:
    try:
        return db.get_custom_instructions()
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Database error reading profile") from exc


@app.put("/api/v1/profile", dependencies=[Depends(require_token)])
def put_profile(req: CustomInstructionsRequest) -> dict:
    try:
        return db.set_custom_instructions(req.about_user, req.response_style)
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Database error updating profile") from exc


@app.get("/api/v1/chat/{session_id}", dependencies=[Depends(require_token)])
def get_chat_session(session_id: str) -> dict:
    try:
        return {
            "session_id": session_id,
            "messages": db.get_full_history(session_id),
            "pending_action": db.get_pending_action(session_id),
        }
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Database error reading session") from exc


@app.delete("/api/v1/chat/{session_id}", dependencies=[Depends(require_token)])
def clear_chat(session_id: str) -> dict:
    try:
        return {"cleared": db.clear_session(session_id)}
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Database error clearing session") from exc


@app.get("/api/v1/memory", dependencies=[Depends(require_token)])
def get_memory() -> dict:
    try:
        return {"memories": db.list_memories()}
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Database error reading memories") from exc


@app.post("/api/v1/memory", status_code=201,
          dependencies=[Depends(require_token)])
def post_memory(req: MemoryCreate) -> dict:
    try:
        mid = db.add_memory(req.category, req.fact)
        tier = intelligence.classify_memory_tier(req.category, req.fact)
        return {"id": mid, "category": req.category, "tier": tier, "fact": req.fact.strip()}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Database error saving memory") from exc


@app.patch("/api/v1/memory/{memory_id}", dependencies=[Depends(require_token)])
def patch_memory(memory_id: int, req: MemoryUpdate) -> dict:
    try:
        updated = db.update_memory(memory_id, req.fact, req.category)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Database error updating memory") from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Memory not found")
    return updated


@app.delete("/api/v1/memory/{memory_id}", dependencies=[Depends(require_token)])
def delete_memory(memory_id: int) -> dict:
    try:
        if not db.delete_memory(memory_id):
            raise HTTPException(status_code=404, detail="Memory not found")
        return {"deleted": memory_id}
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="Database error deleting memory") from exc


_VOICE_MAP = {
    "en": "en-GB-RyanNeural",
    "ta": "ta-IN-ValluvarNeural",
    "hi": "hi-IN-MadhurNeural",
}

_ALLOWED_TTS_VOICES = {
    "en-GB-RyanNeural",
    "en-GB-SoniaNeural",
    "en-US-GuyNeural",
    "en-US-JennyNeural",
    "en-IN-PrabhatNeural",
    "en-IN-NeerjaNeural",
    "ta-IN-ValluvarNeural",
    "ta-IN-PallaviNeural",
    "hi-IN-MadhurNeural",
    "hi-IN-SwaraNeural",
}


def _clean_tts_text(text: str) -> str:
    cleaned = re.sub(r"```[\s\S]*?```", " code block ", text)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"[#*_~>]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _format_edge_rate(rate: float) -> str:
    pct = int(round((rate - 1.0) * 100))
    return f"+{pct}%" if pct >= 0 else f"{pct}%"


@app.post("/api/v1/tts", dependencies=[Depends(require_token)])
async def synthesize_tts(req: TtsRequest) -> dict:
    cleaned = _clean_tts_text(req.text)
    if not cleaned:
        raise HTTPException(status_code=422, detail="No speakable text provided")

    lang = (req.language or "en").lower().split("-")[0].strip()
    req_voice = (req.voice or "").strip()
    voice = req_voice if req_voice in _ALLOWED_TTS_VOICES else _VOICE_MAP.get(lang, _VOICE_MAP["en"])

    try:
        import edge_tts
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="TTS engine unavailable") from exc

    chunks: list[bytes] = []
    try:
        if abs(req.rate - 1.0) >= 0.01:
            communicate = edge_tts.Communicate(cleaned, voice, rate=_format_edge_rate(req.rate))
        else:
            communicate = edge_tts.Communicate(cleaned, voice)
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                chunks.append(chunk["data"])
    except Exception as exc:
        raise HTTPException(status_code=502, detail="TTS synthesis failed") from exc

    if not chunks:
        raise HTTPException(status_code=502, detail="TTS returned empty audio")

    return {
        "audio_base64": base64.b64encode(b"".join(chunks)).decode("ascii"),
        "mime": "audio/mpeg",
        "voice": voice,
        "rate": req.rate,
    }
