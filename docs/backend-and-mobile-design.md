# Alfred Backend & Mobile Architecture: System Design

> **Document Status:** PROPOSED / DESIGN ONLY (No implementation code until approved)  
> **Target Systems:** Cloud FastAPI Backend + React Native Android Client + Windows Laptop Satellite Agent  
> **Author:** Antigravity (Google DeepMind Agent)  
> **References:** `docs/PROJECT_BRIEF.md`, `docs/job-assistant-design.md`

---

## 1. Executive Summary & Cloud-First Topology

### 1.1 The Priority Shift
Alfred is a personal assistant for one user (Yasar). Per the owner's updated priority, **Alfred must work anywhere on his phone like the ChatGPT and Claude apps, completely independent of whether his laptop is turned on or off.**

The laptop is no longer the central server or an architectural prerequisite for voice conversation. Instead:
1. **Primary Path (Everyday Assistant):** The Android phone connects directly to an **always-on cloud-hosted FastAPI backend**. The cloud backend manages authentication, conversation history, long-term memory facts, and routes queries directly to low-latency LLM APIs (Gemini and Groq). Yasar can talk or chat with Alfred while traveling, commuting, or away from his desk.
2. **Secondary Satellite Path (Laptop Features):** The Windows laptop agent is an optional satellite worker. When Yasar's laptop is awake and connected, it opens an **outward-only secure WebSocket connection** to the cloud backend. It handles laptop-specific tasks: J1/J2 job application automation (using local `profile.json` and resumes) and future PC control. When the laptop is off, all conversational features continue running without interruption.

```mermaid
flowchart TD
    subgraph MobileDevice ["Android Phone (Everyday Companion)"]
        MobileVoice["Voice / Chat Interface\n(On-Device STT + Streaming TTS)"]
        MobileShare["Android Share Target\n(ACTION_SEND Job URLs)"]
        MobileStorage["Keystore Secure Storage\n(Auth Token + Preferences)"]
    end

    subgraph CloudHost ["Always-On Cloud Backend (FastAPI)"]
        AuthMiddleware["Token Auth & Rate Limiter"]
        BrainEngine["Brain Cascade Router\n(Gemini -> Groq -> Canned)"]
        CloudDB[("Persistent Cloud DB\n(Chat History, Memory, Queue)")]
        ToolsHub["Server Tools\n(Web Search, Open-Meteo Weather)"]
        WSHub["Satellite Agent Gateway\n(WebSocket Manager)"]
    end

    subgraph LLMProviders ["External Cloud Intelligence"]
        GeminiAPI["Google Gemini 2.5 Flash / Flash Lite"]
        GroqAPI["Groq Llama 3.3 70B (Fast Fallback)"]
    end

    subgraph LaptopSatellite ["Windows Laptop (Optional Satellite Worker)"]
        LaptopAgent["Alfred Laptop Agent\n(Outward WSS Client)"]
        LocalData[("Local Secure Data Dir\n(~/.alfred: profile.json, resumes)")]
        PlaywrightSandbox["Playwright Browser Engine\n(Isolated Chrome Profile)"]
    end

    %% Mobile to Cloud interactions (Primary Path)
    MobileVoice <-->|"HTTPS SSE / REST\n(Streaming Chat, Latency < 800ms)"| AuthMiddleware
    MobileShare -->|"POST /jobs/queue"| AuthMiddleware
    AuthMiddleware --- BrainEngine
    AuthMiddleware --- CloudDB
    BrainEngine <-->|"SSE Stream"| GeminiAPI
    BrainEngine <-->|"Failover Stream"| GroqAPI
    BrainEngine <--> ToolsHub

    %% Cloud to Laptop interactions (Secondary Satellite Path)
    LaptopAgent <-->|"Outward WSS Connection\n(Zero Inbound Ports, When Awake)"| WSHub
    WSHub --- CloudDB
    LaptopAgent --- LocalData
    LaptopAgent --- PlaywrightSandbox
```

---

## 2. Cloud Hosting Evaluation & Recommendation

To run Alfred's small FastAPI service 24/7 without laptop dependency, we evaluated four hosting options across free and budget tiers.

### 2.1 Hosting Comparison Matrix

| Evaluation Dimension | **Oracle Cloud (OCI) Always Free** | **Render Free Web Service** | **Koyeb Free Tier** | **Hetzner Cloud (CAX11 VPS)** |
| :--- | :--- | :--- | :--- | :--- |
| **Current Free / Cost Terms** | **100% Free Forever**<br>Up to 4 OCPU ARM Ampere A1 cores, 24 GB RAM, 200 GB block storage, 10 TB/mo egress. | **100% Free**<br>0.1 vCPU, 512 MB RAM, 750 free instance hours per month. | **100% Free**<br>1 Nano service: 0.1 vCPU, 512 MB RAM, 2 GB SSD, 55 free credits/mo. | **Paid (€3.79/mo ~ ₹350/mo)**<br>2 Ampere ARM vCPUs, 4 GB RAM, 40 GB NVMe SSD, 20 TB traffic. |
| **Sleep & Cold-Start Behavior** | **Always-On (0s Cold Start)**<br>Never sleeps or spins down. Always available. | **Severe Sleep (50s+ Cold Start)**<br>Spins down after 15 mins of inactivity. Next request stalls 50–60 seconds. | **Sleeps after 1 hr (1–5s Cold Start)**<br>Scales to zero after 1 hour idle. Cold start is fast (1–5s) via MicroVMs. | **Always-On (0s Cold Start)**<br>Full virtual server running 24/7. Zero spin-down. |
| **Credit Card Required?** | **YES**<br>Card required at signup for identity verification ($1 refundable pre-auth). | **NO**<br>No credit card required to deploy web services. | **YES**<br>Card required to prevent abuse ($29 temporary pre-auth hold). | **YES / PayPal**<br>Card or verified PayPal required. |
| **Resource & Network Limits** | Plentiful (24 GB RAM is far beyond requirements). Fixed public IPv4 included. | Strict: 512 MB RAM max, no persistent disk on free tier, shared CPU. | 512 MB RAM max, no persistent volume on free tier, single service limit. | Generous: 4 GB RAM, dedicated NVMe, dedicated IPv4/IPv6, root Linux access. |
| **Operational Risks** | 1. Strict anti-fraud signup gate can reject cards.<br>2. Idle instance reclamation rule if CPU utilization 95th percentile is under 20% over 7 days (can be bypassed by switching to a Pay-As-You-Go account with $0 spend or running a light heartbeat). | **Unusable for voice in cold state:** A 50-second freeze when Yasar opens the app renders conversational voice unusable unless an external pinger (e.g. UptimeRobot) pings it every 10 mins. | 1. $29 card hold during signup.<br>2. 512 MB RAM requires lean Python runtime (Uvicorn + single worker). | Not free (~₹350/mo). Requires standard Linux server administration (Docker, systemd, Caddy/Nginx). |

### 2.2 Recommendation & Strategy

> [!IMPORTANT]
> **Primary Recommendation:** **Oracle Cloud Infrastructure (OCI) Always Free ARM Instance**  
> **Reasoning:** Alfred is a voice assistant. A conversational voice interaction demands immediate responsiveness (Time-To-First-Token $< 800\text{ ms}$). Render's 50-second cold-start delay destroys the voice experience. OCI provides a genuine, 24/7 dedicated virtual machine with 24 GB RAM and zero spin-down at $0.00 cost.  
> *Mitigation for OCI Idle Reclamation:* Once registered, upgrade the account to "Pay-As-You-Go" (PAYG). In OCI, PAYG accounts keep the exact same Always-Free tier allowances ($0 billing if within limits) but are permanently exempt from idle instance reclamation.

> [!TIP]
> **Fallback Recommendation (If OCI Card Signup Fails):**
> 1. **Zero-Cost Path:** Use **Render Free Tier** paired with a free external cron monitor (e.g. [cron-job.org](https://cron-job.org) or UptimeRobot) sending a `GET /health` ping every 10 minutes to prevent the container from sleeping.
> 2. **Low-Cost Rock-Solid Path:** **Hetzner CAX11 VPS (€3.79/mo ~ ₹350/mo)**. For the price of one coffee a month, this yields full root access, persistent SQLite/PostgreSQL storage, dedicated IPv4, and zero risk of arbitrary free-tier suspensions.

---

## 3. Backend Data Architecture & Privacy Invariants

The backend must store what is necessary to give Yasar a continuous, personalized conversational experience without ever holding sensitive identity files.

### 3.1 What is Stored in the Cloud Database
We use SQLite (backed by Litestream for replication) or PostgreSQL:

1. **Conversation History (`chat_messages`):**
   - Retains the rolling dialog history for multi-turn context (e.g., last 20 messages per session).
   - Fields: `id`, `session_id`, `role` (`user` | `assistant`), `content`, `tokens_used`, `created_at`.
2. **Remembered Facts (`memories`):**
   - Explicitly remembered personal facts and preferences (e.g., *"Prefers answers in bullet points when discussing code"*, *"Lives in Bangalore"*, *"Prefers Tamil for casual banter"*).
   - Fields: `id`, `category` (`preference` | `fact` | `instruction`), `fact_text`, `source_turn_id`, `created_at`, `updated_at`.
3. **Job Queue Stubs (`job_queue`):**
   - Stores URLs shared from the phone awaiting processing.
   - Fields: `job_id`, `url`, `status` (`QUEUED` | `PROCESSING` | `AWAITING_INPUT` | `MATCHED` | `FAILED`), `company`, `role_title`, `match_score`, `created_at`.
4. **Audit Log (`audit_logs`):**
   - Hash-only audit trail of actions taken, without secret tokens or personal values.

### 3.2 View & Delete API Specifications

Yasar must have complete visibility and control over his stored data directly from the phone app or CLI.

```mermaid
sequenceDiagram
    autonumber
    actor Yasar as Yasar (Phone)
    participant API as FastAPI Backend
    participant DB as Cloud Database

    Note over Yasar,API: Inspecting & Pruning Long-Term Memory
    Yasar->>API: GET /api/v1/memory (Bearer Token)
    API->>DB: SELECT * FROM memories
    DB-->>API: List of memory facts
    API-->>Yasar: 200 OK [ {id: 1, fact: "Prefers concise technical answers"}, ... ]

    Yasar->>API: DELETE /api/v1/memory/1
    API->>DB: DELETE FROM memories WHERE id = 1
    DB-->>API: 1 row affected
    API-->>Yasar: 200 OK {"status": "deleted", "id": 1}

    Note over Yasar,API: Clearing Chat Conversation History
    Yasar->>API: DELETE /api/v1/chat/history?session_id=current
    API->>DB: DELETE FROM chat_messages WHERE session_id = 'current'
    DB-->>API: Deleted
    API-->>Yasar: 200 OK {"status": "cleared", "messages_removed": 14}
```

- **`GET /api/v1/memory`**: Lists all active remembered facts with their IDs and timestamps.
- **`POST /api/v1/memory`**: Manually creates a remembered fact (`{"fact_text": "...", "category": "preference"}`).
- **`DELETE /api/v1/memory/{memory_id}`**: Permanently deletes a specific fact.
- **`DELETE /api/v1/chat/history`**: Clears chat history for the active session or all sessions.
- **`GET /api/v1/user/export`**: Returns a JSON bundle containing all stored chat messages and memories for full data portability.

### 3.3 Strict Negative Privacy Invariants

> [!CAUTION]
> **Cloud Backend Strict Negative Invariants:**
> 1. The cloud backend **MUST NOT** store, accept, or host Yasar's `profile.json`, resume PDFs, docx files, browser cookies, passwords, or personal identity numbers.
> 2. The cloud database schema has **no table, column, or blob field** for resume files or personal profiles.
> 3. Any API request attempting to upload file attachments or raw profile documents is rejected at the middleware level with `403 Forbidden` (`{"error": "Personal documents must remain strictly on local laptop"}`).
> 4. Job screening questions sent to the phone carry only the abstract field label (e.g. *"Notice Period"*) and prompt; values are merged locally on the laptop.

### 3.4 Authentication & Rate Limiting

- **Authentication:** Single-user bearer token (`ALFRED_SECRET_TOKEN`) configured in the server environment. Requests must pass `Authorization: Bearer <TOKEN>`. Tokens are verified using constant-time comparison (`secrets.compare_digest`) to prevent timing attacks.
- **Rate Limiting (SlowAPI / In-Memory Leaky Bucket):**
  - `POST /api/v1/chat/stream`: 30 requests / minute (ample for conversation, protects API quotas).
  - `GET /api/v1/memory`: 60 requests / minute.
  - `POST /api/v1/jobs/queue`: 30 requests / minute.
  - Invalid auth attempts: 5 failed attempts locks IP for 15 minutes.

---

## 4. Brain Architecture, Tools & Latency Target

### 4.1 Brain Fallback Cascade
The brain module on the cloud backend mirrors the battle-tested desktop prototype logic:

```mermaid
flowchart TD
    UserPrompt["Incoming User Utterance"] --> BrainRouter{"Brain Router"}
    
    BrainRouter -->|"1. Primary Brain"| Gemini["Google Gemini API\n(gemini-2.5-flash / gemini-3.5-flash-lite)\nFast, high quality, function calling"]
    
    Gemini -->|"Success (SSE Stream)"| MobileClient["Mobile Client (Chunk-by-Chunk Audio)"]
    
    Gemini -.->|"HTTP 429 / 503 / Timeout"| GroqFailover["2. Fast Fallback Brain\nGroq API (Llama 3.3 70B Versatile)\nExtreme low latency (~200ms TTFT)"]
    
    GroqFailover -->|"Success (SSE Stream + Notice)"| MobileClient
    
    GroqFailover -.->|"HTTP 429 / Error"| CannedFallback["3. Canned Voice Apology\n'I am having trouble connecting to my brain right now.\nPlease give me a moment.'"]
    
    CannedFallback --> MobileClient
```

- **Fallback Honesty Rule:** When Gemini fails and Groq takes over, the backend prepends a brief system context note: *"You are operating as Alfred's fallback brain. Be direct, concise, and do not claim to run local laptop tools."* The response metadata includes `fallback_active: true`.
- **Persona & Tone:** Alfred speaks as a **smart, friendly peer** (inspired by Iron Man's Jarvis, but realistic and grounded). No butler servitude, no *"Sir"*, no *"At your service"*. Plain spoken English and Tamil. Concise answers: 2–3 sentences for general questions unless an in-depth explanation is requested. Spoken replies never contain markdown asterisks, bullet lists, or code blocks.

### 4.2 Cloud-Side Server Tools
The cloud backend runs two lightweight, cloud-native tools that execute without touching Yasar's laptop:
1. **Web Search (`web_search`):** Uses DuckDuckGo HTML / SearXNG to fetch quick facts, sports scores, or news when the model triggers a search. Returns a 2-sentence plain text summary.
2. **Weather (`get_weather`):** Uses [Open-Meteo](https://open-meteo.com) API (100% free, no API key needed, high precision based on latitude/longitude coordinates sent from phone or default home city Bangalore).

### 4.3 Streaming Protocol (`POST /api/v1/chat/stream`)
Uses Server-Sent Events (SSE) with `text/event-stream; charset=utf-8`:
```text
event: token
data: {"delta": "Hey "}

event: token
data: {"delta": "Yasar, "}

event: token
data: {"delta": "rain is expected in Bangalore by 4 PM."}

event: meta
data: {"model": "gemini-2.5-flash", "first_token_ms": 340, "total_tokens": 28}

event: done
data: {}
```

### 4.4 Measured Time-To-First-Token (TTFT) Budget
For natural voice conversation, latency must feel instantaneous.

$$\text{Total Voice Latency} = T_{\text{STT}} + T_{\text{Network}} + T_{\text{Backend Auth}} + T_{\text{LLM TTFT}} + T_{\text{TTS Start}}$$

| Component | Target Budget | Notes |
| :--- | :--- | :--- |
| **On-Device STT (Phone)** | $100 - 150\text{ ms}$ | Native Android Google Speech Recognizer returns final utterance instantly on silence. |
| **Mobile-to-Cloud Round Trip** | $50 - 80\text{ ms}$ | 4G/5G/Wi-Fi to cloud hosting region. |
| **FastAPI Backend Overhead** | $< 10\text{ ms}$ | Bearer token check, session memory retrieval, prompt formatting. |
| **LLM Time-To-First-Token** | **$250 - 450\text{ ms}$** | Gemini 2.5 Flash Lite or Groq Llama 3.3 70B. |
| **Cloud-to-Mobile Token Return** | $50 - 80\text{ ms}$ | First SSE chunk arrival on phone. |
| **Mobile TTS Synthesizer** | $80 - 120\text{ ms}$ | Native Android TTS or edge-tts streams audio on first complete phrase. |
| **Total Voice-to-Voice Latency** | **$\mathbf{\le 650 - 900\text{ ms}}$** | Well within the comfortable human conversational window ($< 1.0\text{ s}$). |

---

## 5. React Native Mobile Application Architecture

### 5.1 Architecture Overview
- **Framework:** React Native with Expo bare workflow / development build (`npx expo run:android`), enabling full access to Android native intent filters and background services.
- **Audio Pipeline:**
  - **Speech-to-Text (STT):** Uses on-device Android SpeechRecognizer (`@react-native-voice/voice` or Android native module). Zero cost, offline support, instantaneous end-of-speech detection.
  - **Text-to-Speech (TTS):** Native Android TextToSpeech engine with Indian English (`en-IN`) and Tamil (`ta-IN`) neural voices, or streamed chunks from `edge-tts`.

### 5.2 Screen Specifications
1. **Chat & Voice Screen (Primary View):**
   - Clean, uncluttered interface.
   - Large central microphone button with live volume waveform animation.
   - Streaming text bubbles with real-time word fade-in.
   - Spoken audio mute/unmute toggle.
2. **Memory Management Screen:**
   - Visual cards showing all facts Alfred has remembered about Yasar.
   - One-tap delete button per memory card.
   - "Clear Entire Chat History" button with confirmation.
3. **Jobs Queue Screen:**
   - Displays links shared via the Android share sheet.
   - Status indicators: `Queued (Waiting for Laptop)`, `Processing`, `Awaiting Input`, `Matched (85%)`.
   - Tap card to view extracted role details or decision prompt.
4. **Settings Screen:**
   - Backend URL configuration (`https://alfred.yourdomain.com`).
   - Secret Token input (stored in Android Keystore via `react-native-keychain`).
   - Connection status pill (Green = Backend Online; Blue = Laptop Satellite Connected; Gray = Laptop Offline).

### 5.3 Android Share Target Flow (`ACTION_SEND`)
When Yasar spots an interesting job opening in LinkedIn, Naukri, or Chrome:
1. Tap **Share** $\rightarrow$ Select **Alfred**.
2. An overlay bottom sheet appears instantly:
   - Displays extracted URL and domain favicon.
   - Button: **"Queue to Alfred"**.
3. App calls `POST /api/v1/jobs/queue` in the background with bearer token.
4. Shows a quick toast: *"Job queued! Alfred will parse it next time your laptop is on."* and auto-dismisses in 1.5 seconds.

---

## 6. Laptop Satellite Agent Integration (Optional Link)

The laptop agent is an outward-bound worker daemon that runs silently in the background on Yasar's Windows PC.

### 6.1 Outward-Only Connection
- The laptop agent opens a persistent secure WebSocket: `wss://<cloud-backend>/ws/agent`.
- **Zero Inbound Ports:** No port forwarding, no public IP needed on the laptop. Works behind any home Wi-Fi or mobile hotspot NAT.
- **Heartbeat & Reconnection:** Pings every 30 seconds. On Wi-Fi reconnect or laptop resume from sleep, it reconnects using exponential backoff with jitter:
  $$T_{\text{backoff}} = \min(60, 2^{\text{attempt}} + \text{rand}(0, 1)) \text{ seconds}$$

### 6.2 Laptop Offline / Sleep Behavior
- When the laptop is off, queued job URLs simply accumulate in the cloud database `job_queue` table with status `QUEUED`.
- When Yasar opens his laptop lid:
  1. Laptop agent connects and sends `{"type": "AGENT_HELLO", "agent_version": "1.0"}`.
  2. Cloud backend replies with pending queued jobs: `{"type": "DISPATCH_JOB", "job_id": "...", "url": "..."}`.
  3. Laptop agent processes each job using the Phase J1 Playwright reader, evaluates against local `~/.alfred/profile.json`, updates match notes in `job_matches.md`, and reports status back to the cloud.
  4. If a field needs Yasar's input, the laptop sends `{"type": "QUESTION", "field": "Notice Period"}` to the cloud, triggering a push notification to Yasar's phone.

---

## 7. Phased Implementation Milestones

```mermaid
gantt
    title Alfred Phased Development Roadmap
    dateFormat  X
    axisFormat Phase %x
    section Backend
    Phase B1: Cloud Backend Core & Deployment     : 0, 1
    section Mobile Client
    Phase M1: Mobile App Core (Chat & Auth)       : 1, 2
    Phase M2: Mobile Voice Loop (STT & TTS)       : 2, 3
    Phase M3: Mobile Share Target & Job Queue UI  : 3, 4
    section Advanced Features
    Phase W1: On-Device Wake Word ('Hey Alfred')  : 4, 5
    Phase L1: Laptop Satellite Integration        : 5, 6
```

### Phase B1: Cloud Backend Core & Deployment
- **Goal:** Deliver an always-on cloud FastAPI service handling auth, chat streaming, memory management, and deployment.
- **Deliverables:**
  - FastAPI app with Bearer token authentication middleware and rate limiting.
  - Streaming `/api/v1/chat/stream` wired to existing `brain.py` cascade (Gemini 2.5 Flash -> Groq Llama 3.3 70B -> Canned).
  - Memory endpoints (`GET/POST/DELETE /api/v1/memory`) and chat history management using SQLite.
  - Server-side tools: DuckDuckGo search and Open-Meteo weather.
  - Dockerfile and automated deployment recipe for Oracle Cloud / Render / Hetzner.
- **Test Strategy:** Automated tests with `pytest` and `httpx.AsyncClient` verifying streaming chunks, fallback failover, token verification, and memory CRUD operations.

### Phase M1: Mobile App Core (React Native)
- **Goal:** Deliver an installable Android APK that connects to the cloud backend for text-based chat and memory management.
- **Deliverables:**
  - React Native Android project (Expo bare workflow).
  - Secure token storage using `react-native-keychain`.
  - Chat screen with real-time SSE token streaming and conversation history view.
  - Memory management screen allowing viewing and deletion of stored facts.
- **Test Strategy:** Jest unit tests for token storage and SSE event parser; live APK test communicating with the deployed cloud backend over mobile 4G/5G.

### Phase M2: Mobile Voice Loop (STT & TTS)
- **Goal:** Enable hands-on voice conversation on the phone.
- **Deliverables:**
  - Push-to-talk voice recording button with volume meter.
  - On-device speech recognition via Android SpeechRecognizer (English & Tamil).
  - Low-latency TTS playback streaming sentence-by-sentence.
- **Test Strategy:** Real-device voice testing measuring Time-To-First-Token and audio smoothness.

### Phase M3: Mobile Share Target & Job Queue UI
- **Goal:** Enable sharing job URLs from any Android browser directly to Alfred.
- **Deliverables:**
  - Native Android `ACTION_SEND` intent receiver.
  - Job Queue UI screen displaying queued links and match states.
  - Push notification receiver via Firebase Cloud Messaging (FCM) for screening questions.
- **Test Strategy:** Share test from Chrome and LinkedIn app; verify URL is received by cloud `POST /jobs/queue`.

### Phase W1: On-Device Wake Word ("Hey Alfred")
- **Goal:** Enable hands-free voice invocation on the phone.
- **Deliverables:**
  - Integration of a lightweight, low-power wake-word engine (e.g. openWakeWord or Porcupine) running as a foreground service with notification icon.
  - Hands-free wake phrase "Hey Alfred" triggers the voice loop when phone is active.
- **Test Strategy:** Battery benchmark over 4 hours of idle listening; false-positive activation test in conversational ambient noise.

### Phase L1: Laptop Satellite Integration
- **Goal:** Connect the Windows laptop agent to the cloud backend as an optional execution worker.
- **Deliverables:**
  - Outbound WebSocket client daemon on laptop (`wss://<cloud-backend>/ws/agent`).
  - Auto-reconnect with exponential backoff and laptop wake synchronization.
  - Pulls queued jobs, executes J1 qualification matcher against local `~/.alfred/profile.json`, and reports results.
- **Test Strategy:** Integration test sharing URL on phone $\rightarrow$ cloud queues URL $\rightarrow$ laptop awakes and matches $\rightarrow$ phone receives summary notification.

---

## 8. Privacy & Data Retention Analysis

A comprehensive audit of what each service in the topology sees, processes, and retains:

| Provider / Entity | **Data Received** | **Data NOT Received (Strict Invariants)** | **Retention & Logging Policy** |
| :--- | :--- | :--- | :--- |
| **Google Gemini API** | User prompt text, rolling conversation history turns, tool outputs (search/weather text). | **NEVER receives:** `profile.json`, resumes, passwords, browser cookies, raw audio recordings. | On paid / API key tier, Google **does not train** on customer API prompts or outputs. Data is retained ephemerally for abuse detection (up to 30 days) and then permanently deleted. |
| **Groq API (Fallback)** | User prompt text and system instruction when Gemini fails. | **NEVER receives:** Personal documents, files, audio, passwords. | Groq does not use customer API inputs/outputs for training. Operational request logs are retained for a rolling 30 days for debugging, then purged. |
| **Firebase (FCM)** | Notification delivery metadata: `job_id`, abstract field prompt (e.g. *"Notice period question"*). | **NEVER receives:** Full resume data, candidate profile answers, chat history. | Google Play Services routes push packets. Message payloads are discarded immediately upon successful delivery to the phone, or expired after 28 days if device is unreachable. |
| **Cloud Hosting Host (OCI / Hetzner)** | Encrypted SQLite database containing chat turns, memory facts, job URLs, server access logs. | **NEVER receives:** Local laptop files, resumes, `profile.json`, browser history, passwords. | 100% under Yasar's direct ownership and control. Data persists on the VPS virtual disk until Yasar executes a deletion API call or deletes the database file. |
| **Windows Laptop Agent** | **Exclusively holds all sensitive data:** `profile.json`, resume PDFs, isolated Chrome browser profile, local `job_matches.md`. | Only sends outbound abstract status, match percentages, and field labels to the cloud. | Data lives locally in `~/.alfred` outside git and OneDrive. Never exposed to public internet. |

---

## 9. Open Questions for Yasar

Before authoring code for Phase B1 (Cloud Backend Core):

1. **Hosting Provider Selection:**
   - Which hosting route do you want to start with?
     - **Option A (Recommended Free):** Oracle Cloud Always-Free ARM instance (Zero cost, 24/7 dedicated compute, requires credit card for signup).
     - **Option B (Zero Card Free):** Render Free Tier + free 10-minute ping monitor (Zero cost, no credit card, 1-2s delay after wake).
     - **Option C (Budget Paid):** Hetzner CAX11 VPS (€3.79/mo ~ ₹350/mo, dedicated root Linux VM, 100% uptime SLA).
2. **Mobile Voice Synthesis (TTS) Engine:**
   - On Android, do you prefer using the phone's **built-in native Android TTS engine** (instant, zero network latency, works offline, completely free), or streaming high-fidelity neural voices via **edge-tts** from the cloud backend?
3. **Memory Auto-Capture vs. Explicit Command:**
   - When you mention personal details in conversation (e.g., *"I have an interview with Swiggy on Friday"*), should Alfred:
     - **Option A (Explicit Only):** Only save facts when you explicitly say *"Alfred, remember that..."*?
     - **Option B (Intelligent Auto-Capture):** Automatically detect and save key preferences, confirming with a short spoken note (*"I've made a note of that"*), while letting you review/delete it anytime from the app's Memory screen?
4. **Tamil Voice Mode:**
   - For Tamil interactions, should Alfred detect language dynamically per utterance (speaking Tamil when you speak Tamil, and English when you speak English), or do you prefer an explicit language toggle in the mobile app settings?

---

*End of Design Document. Awaiting user feedback on open questions before proceeding to Phase B1.*
