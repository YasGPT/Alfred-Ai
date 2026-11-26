"""Alfred local backend — FastAPI app.

Exposes the existing Python AI brain (brain.py) over HTTP for the
Android app. Desktop-only modules (jarvis.py, mic, TTS, tools) are
never imported here.
"""
import asyncio
import json
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

# Repo root on sys.path so `import brain` works when running from backend/.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import config, db  # noqa: E402

import brain  # noqa: E402  (env must be set first — see app.config)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    yield


app = FastAPI(title="Alfred Backend", version="0.1.0", lifespan=lifespan)

# LAN dev: allow the RN dev client / any local origin. Tighten for cloud later.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- auth ----------

def require_token(authorization: str | None = Header(default=None)) -> None:
    """If ALFRED_TOKEN is configured, require `Authorization: Bearer <token>`.

    With no token configured the backend is open — acceptable only on a
    trusted LAN during local development.
    """
    if not config.ALFRED_TOKEN:
        return
    expected = f"Bearer {config.ALFRED_TOKEN}"
    if authorization != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing token")


# ---------- schemas ----------

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=config.MAX_MESSAGE_CHARS)
    session_id: str | None = Field(default=None, max_length=64)
    language: str | None = Field(default=None, max_length=16)


class MemoryCreate(BaseModel):
    fact: str = Field(min_length=1, max_length=1000)
    category: str = Field(default="general", max_length=64)


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    backend: str | None = None


# ---------- routes ----------

@app.get("/api/v1/health")
def health(_: None = Depends(require_token)) -> dict:
    return {"status": "ok", "service": "alfred-backend"}


def _history_for(session_id: str) -> list[dict]:
    history = db.get_history(session_id)
    return history[-config.HISTORY_TURNS:]


@app.post("/api/v1/chat", response_model=ChatResponse,
          dependencies=[Depends(require_token)])
async def chat(req: ChatRequest) -> ChatResponse:
    session_id = req.session_id or uuid.uuid4().hex[:12]
    db.save_message(session_id, "user", req.message)
    history = _history_for(session_id)
    # history already includes the just-saved user message as last entry;
    # drop it since ask_stream takes the prompt separately.
    history = history[:-1]

    try:
        reply = await asyncio.wait_for(
            asyncio.to_thread(lambda: brain.ask(req.message, history)),
            timeout=config.CHAT_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="AI backend timed out")
    except Exception as exc:  # brain failures -> clean 502, no internals leak
        raise HTTPException(status_code=502,
                            detail="AI backend unavailable") from exc

    db.save_message(session_id, "assistant", reply)
    return ChatResponse(session_id=session_id, reply=reply,
                        backend=brain.backend_name())


@app.post("/api/v1/chat/stream", dependencies=[Depends(require_token)])
async def chat_stream(req: ChatRequest):
    """Server-Sent Events: token chunks, then a final `done` event."""
    session_id = req.session_id or uuid.uuid4().hex[:12]
    db.save_message(session_id, "user", req.message)
    history = _history_for(session_id)[:-1]

    async def event_gen():
        full = []
        try:
            loop = asyncio.get_running_loop()
            # brain.ask_stream is sync; run its __next__ on a worker thread
            # via an async iterator bridge.
            gen = brain.ask_stream(req.message, history)
            sentinel = object()

            def _next():
                try:
                    return next(gen)
                except StopIteration:
                    return sentinel

            while True:
                piece = await loop.run_in_executor(None, _next)
                if piece is sentinel:
                    break
                full.append(piece)
                yield f"data: {json.dumps({'type': 'token', 'text': piece})}\n\n"
        except Exception:
            yield f"data: {json.dumps({'type': 'error', 'detail': 'AI backend unavailable'})}\n\n"
            return
        reply = "".join(full)
        db.save_message(session_id, "assistant", reply)
        done = {"type": "done", "session_id": session_id,
                "backend": brain.backend_name()}
        yield f"data: {json.dumps(done)}\n\n"

    return StreamingResponse(
        event_gen(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/v1/memory", dependencies=[Depends(require_token)])
def get_memory() -> dict:
    return {"memories": db.list_memories()}


@app.post("/api/v1/memory", status_code=201,
          dependencies=[Depends(require_token)])
def post_memory(req: MemoryCreate) -> dict:
    mid = db.add_memory(req.category, req.fact)
    return {"id": mid, "category": req.category, "fact": req.fact}


@app.delete("/api/v1/memory/{memory_id}", dependencies=[Depends(require_token)])
def delete_memory(memory_id: int) -> dict:
    if not db.delete_memory(memory_id):
        raise HTTPException(status_code=404, detail="Memory not found")
    return {"deleted": memory_id}


@app.delete("/api/v1/chat/{session_id}", dependencies=[Depends(require_token)])
def clear_chat(session_id: str) -> dict:
    return {"cleared": db.clear_session(session_id)}
