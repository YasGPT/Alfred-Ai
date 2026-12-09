# Alfred Backend (Cloud & Local FastAPI Service)

FastAPI wrapper around `brain.py` + `edge-tts` (`en-GB-RyanNeural` / `ta-IN-ValluvarNeural` / `hi-IN-MadhurNeural`).
Serves the standalone Android APK over HTTPS (cloud) or LAN HTTP. Laptop desktop tools (`jarvis.py`) are never exposed (`TOOLS_ENABLED=0`).

## Deploy to the Cloud (No Laptop Required)

Because mobile apps like ChatGPT and Claude keep API keys on a server (never inside the APK), host this backend once on Render, Railway, Koyeb, or Fly.io using the included [Dockerfile](../Dockerfile) and [render.yaml](../render.yaml):

1. Push this repo to a **private** GitHub repository (ensure `.env` stays untracked).
2. On **Render** (no credit card required for Free Web Service), create a Blueprint / Docker Web Service pointing to your repo.
3. Set environment variable `GEMINI_API_KEY` (and optionally `GROQ_API_KEY`, `ALFRED_TOKEN`) in the Render dashboard.
4. Copy the live service URL (e.g. `https://alfred-backend-xxxx.onrender.com`), put it into `mobile/src/backendConfig.ts` (`DEFAULT_BACKEND_URL`), and run `cd mobile/android && ./gradlew assembleRelease` to build an APK you can share with anyone.

## Run Locally (Development)

From `D:\Projects\Alfred`:

```powershell
C:\Users\acer\AppData\Local\Programs\Python\Python312\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --app-dir backend
```

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/health` | Liveness check |
| POST | `/api/v1/chat` | Chat response + optional Android action |
| POST | `/api/v1/chat/stream` | SSE token stream + final action |
| POST | `/api/v1/tts` | Neural voice synthesis (`en-GB-RyanNeural`, `ta-IN-ValluvarNeural`, `hi-IN-MadhurNeural`) |
| GET/POST/DELETE | `/api/v1/memory` | Manage remembered facts |
| DELETE | `/api/v1/chat/{session_id}` | Clear a session |

## Tests

```powershell
python -m pytest backend/tests -q
```
