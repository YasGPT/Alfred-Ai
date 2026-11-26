# Alfred Backend (local dev server)

FastAPI wrapper around the existing Alfred brain (`brain.py`). Serves the
Android app over LAN. The desktop assistant (`jarvis.py`, mic, TTS, tools)
is untouched and never imported here.

## Run

From the **repository root** (`D:\Projects\Alfred`):

```powershell
C:\Users\acer\AppData\Local\Programs\Python\Python312\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --app-dir backend
```

- `--host 0.0.0.0` is required so the phone can reach it over Wi-Fi.
- Provider keys are read from the repo-root `.env` (same as desktop). Never
  commit `.env`.
- `TOOLS_ENABLED=0` is forced for this process — the phone cannot trigger
  laptop filesystem/system tools.
- Data persists in `backend/alfred.db` (SQLite, gitignored).

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/health` | Liveness check |
| POST | `/api/v1/chat` | Full reply: `{message, session_id?, language?}` |
| POST | `/api/v1/chat/stream` | SSE token stream (`token` events + `done`) |
| GET/POST | `/api/v1/memory` | List / add memories |
| DELETE | `/api/v1/memory/{id}` | Delete a memory |
| DELETE | `/api/v1/chat/{session_id}` | Clear a conversation |

## Config (env)

See `.env.example`. `ALFRED_TOKEN` enables Bearer auth — leave empty only on
a trusted LAN. `CHAT_TIMEOUT_SECONDS` (default 90) caps a single request.

## Tests

```powershell
python -m pytest backend/tests -q
```
