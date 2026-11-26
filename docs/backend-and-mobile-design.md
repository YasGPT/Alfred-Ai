# Alfred Backend & Mobile Architecture: System Design

> **Document Status:** PROPOSED / DESIGN ONLY (No implementation code until approved)  
> **Target Systems:** FastAPI Backend (Cloud/VPS/Local) + React Native Android Client + Windows Laptop Agent  
> **Author:** Antigravity (Google DeepMind Agent)  
> **References:** `docs/PROJECT_BRIEF.md`, `docs/job-assistant-design.md`

---

## 1. Executive Summary & Topology

In accordance with **Alfred's Project Brief**, the final target architecture comprises three interconnected components:
1. **Android App (Voice-first, Mobile Interface):** Carried by Yasar. Provides chat, voice I/O, mobile job link sharing (`Share to Alfred`), real-time notification of job questions, and pre-submit approvals.
2. **Backend (Python FastAPI):** Central nervous system. Holds the master keys, job queue, conversation state, rate limits, and coordinates real-time message routing between phone and laptop.
3. **Laptop Agent (Windows):** Runs locally on Yasar's PC. Holds the sensitive data (`profile.json`, resumes, isolated browser profile), executes tools, controls the Playwright job runner, and initiates **outward-only** connections to the backend.

```mermaid
flowchart LR
    subgraph Mobile ["Android Phone (React Native)"]
        UI["Mobile App UI\n(Chat, Queue, Review)"]
        Share["Android Share Target\n(ACTION_SEND)"]
    end

    subgraph Cloud ["FastAPI Central Backend"]
        Auth["Token Auth & Rate Limiter"]
        Queue["Persistent Job Queue\n(SQLite / PostgreSQL)"]
        Router["WebSocket & SSE Hub"]
    end

    subgraph Laptop ["Windows Laptop Agent"]
        Agent["Alfred Laptop Agent\n(Outward WebSocket Client)"]
        LocalData["Local Store\n(profile.json + resumes/)"]
        Runner["Playwright Runner\n(Isolated Sandbox Profile)"]
    end

    Share -->|"POST /jobs/queue"| Auth
    UI <-->|"REST + SSE / WebSocket"| Router
    Auth --- Queue
    Router --- Queue
    Agent <-->|"Outward WSS Connection\n(Zero Inbound Ports)"| Router
    Agent --- LocalData
    Agent --- Runner
```

---

## 2. FastAPI Backend Specification

### 2.1 Authentication & Security Model
- **Mechanism:** Pre-shared secret token (`ALFRED_SECRET_TOKEN`) configured in server environment.
- **Client Auth:** Clients pass `Authorization: Bearer <TOKEN>` or header `X-Alfred-Token: <TOKEN>`.
- **WebSocket Handshake Auth:** Query parameter `?token=<TOKEN>` or initial connection frame authentication within 3 seconds.
- **Rate Limiting:** Sliding-window rate limiter per client IP:
  - Auth endpoints: 10 requests / minute.
  - Streaming Chat: 30 requests / minute.
  - Queue & Status: 120 requests / minute.

---

### 2.2 Endpoints Specification

#### 1. `POST /api/v1/auth/login`
Verifies client token and establishes session validity.
- **Request:**
  ```json
  {
    "secret_token": "string"
  }
  ```
- **Response (200 OK):**
  ```json
  {
    "status": "authenticated",
    "server_time": "2026-11-26T11:30:00Z",
    "version": "1.0.0"
  }
  ```
- **Errors:** `401 Unauthorized` on mismatch.

---

#### 2. `POST /api/v1/jobs/queue`
Receives a shared job URL from the Android share sheet or voice command. **Accepts strictly a URL.**
- **Request:**
  ```json
  {
    "url": "https://boards.greenhouse.io/example/jobs/12345"
  }
  ```
- **Response (201 Created):**
  ```json
  {
    "job_id": "job_9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
    "url": "https://boards.greenhouse.io/example/jobs/12345",
    "status": "QUEUED",
    "created_at": "2026-11-26T11:30:00Z"
  }
  ```
- **Validation:** Rejects invalid schemes, non-HTTP(S) URLs, or malformed strings with `422 Unprocessable Entity`.

---

#### 3. `GET /api/v1/jobs` & `GET /api/v1/jobs/{job_id}`
Retrieves job queue entries and detailed lifecycle status.
- **Job Status Enum:**
  `QUEUED` $\rightarrow$ `PROCESSING` (J1 parsing) $\rightarrow$ `AWAITING_INPUT` (missing field) $\rightarrow$ `AWAITING_CONFIRMATION` (ready to submit) $\rightarrow$ `SUBMITTED` | `FAILED` | `CANCELLED`.
- **Response (`GET /api/v1/jobs/{job_id}`):**
  ```json
  {
    "job_id": "job_9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
    "url": "https://boards.greenhouse.io/example/jobs/12345",
    "status": "AWAITING_CONFIRMATION",
    "company": "Swiggy",
    "role_title": "Senior Backend Engineer",
    "location": "Bangalore (Hybrid)",
    "match_score": 0.88,
    "filled_values_summary": [
      {"field": "Full Name", "value": "Yasar A"},
      {"field": "Notice Period", "value": "30 days"},
      {"field": "Expected CTC", "value": "16 LPA"},
      {"field": "Resume Attached", "value": "Yasar_Backend_Python.pdf"}
    ],
    "created_at": "2026-11-26T11:30:00Z",
    "updated_at": "2026-11-26T11:32:10Z"
  }
  ```

---

#### 4. `POST /api/v1/jobs/{job_id}/question` & `POST /api/v1/jobs/{job_id}/answer`
Bidirectional Q&A exchange when a form contains an unmapped field (Confidence $< 0.85$).

- **Laptop Agent Posts Question (`POST .../question`):**
  ```json
  {
    "question_id": "q_101",
    "field_label": "Notice Period",
    "prompt_text": "The application asks for your exact notice period in days.",
    "field_type": "number",
    "suggested_value": "30"
  }
  ```
- **Mobile Client Posts Answer (`POST .../answer`):**
  ```json
  {
    "question_id": "q_101",
    "answer": "30",
    "persist_to_profile": true
  }
  ```

---

#### 5. `POST /api/v1/jobs/{job_id}/decision`
Approve or reject the final application submission.
- **Request:**
  ```json
  {
    "decision": "APPROVE",
    "notes": "Looks good, proceed to submit."
  }
  ```
  *(Values for `decision`: `"APPROVE"`, `"REJECT"`, `"MANUAL_TAKEOVER"`)*
- **Response (200 OK):**
  ```json
  {
    "job_id": "job_9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
    "status": "SUBMITTED",
    "timestamp": "2026-11-26T11:33:00Z"
  }
  ```

---

#### 6. `POST /api/v1/chat/stream` (SSE Chat Stream)
Provides conversational AI responses to the Android app with real-time text streaming.
- **Request:**
  ```json
  {
    "prompt": "What jobs did you process today?",
    "history": [
      {"role": "user", "content": "Hello"},
      {"role": "assistant", "content": "Hey Yasar, what's up?"}
    ]
  }
  ```
- **Response Format:** `text/event-stream; charset=utf-8`
  ```text
  event: token
  data: {"delta": "You "}

  event: token
  data: {"delta": "have "}

  event: token
  data: {"delta": "two jobs queued."}

  event: meta
  data: {"backend": "gemini", "model": "gemini-3.5-flash-lite", "first_token_ms": 380}

  event: done
  data: {}
  ```

---

## 3. Laptop Agent Connectivity & Offline Resiliency

### 3.1 Outward-Only WebSocket Connection
To satisfy Hard Rule 1 (never expose open inbound laptop ports to the internet), the laptop agent connects **outward** to the backend:

```
[Windows Laptop Agent] ────────(WSS Outbound Handshake)────────► [FastAPI Backend]
(No inbound ports, behind NAT)                                   (Public HTTPS/WSS)
```

- **Protocol:** Secure WebSockets (`wss://api.alfred.domain/ws/agent`).
- **Heartbeat & Keep-Alive:** Periodic ping/pong frames every 25 seconds.
- **Automatic Reconnection:** Exponential backoff with random jitter:
  $$\text{Delay} = \min(60, 2^{\text{attempt}} + \text{rand}(0, 1)) \text{ seconds}$$
  Attempts reconnect immediately on network change (resuming from sleep/Wi-Fi reconnect).

### 3.2 Tailscale Alternative Evaluation
An alternative connectivity path is a private **Tailscale Tailnet**:
- *Pros:* End-to-end encrypted WireGuard mesh, zero public domain setup, instant direct device-to-device routing.
- *Cons:* Both phone and laptop must have Tailscale running constantly, which increases battery drain on Android and requires background VPN management.
- *Recommendation:* **Outbound WebSocket to a hosted FastAPI server is preferred** for lower mobile battery overhead and standard HTTP/HTTPS ingress.

### 3.3 Handling Laptop Offline / Sleep States
When Yasar closes his laptop lid or powers off:
1. **Queue Persistence:** Jobs received via mobile sharing are saved in the backend's persistent database (`jobs` table with status `QUEUED`).
2. **TTL & Expiry:** Jobs carry a configurable TTL (default: 48 hours). If the laptop remains offline past 48 hours, the job transitions to `EXPIRED`.
3. **Re-synchronization on Wake:** The instant the laptop reconnects:
   - Handshake sends `{"type": "AGENT_HELLO", "agent_version": "1.0"}`.
   - Backend dispatches pending queued jobs in FIFO order: `{"type": "DISPATCH_JOB", "job_id": "...", "url": "..."}`.
   - The laptop agent notifies Yasar by voice: *"Yasar, while you were away I received 2 job links from your phone. Should I process them?"*

---

## 4. Notifications Architecture (FCM vs. WebSocket)

Mobile notifications alert Yasar when a job form has a question or is awaiting final approval.

| Evaluation Metric | **Firebase Cloud Messaging (FCM)** | **WebSocket-Only Connection** |
| :--- | :--- | :--- |
| **Android Background Reliability** | **Extremely High:** Android OS natively supports FCM high-priority wakeups even during deep Doze mode. | **Poor:** Android OS aggressively terminates background sockets after minutes to preserve battery unless run as a foreground service with a persistent notification. |
| **Battery Consumption** | **Negligible:** Leverages Google Play Services shared push connection already running on the device. | **High:** Requires keeping an active CPU wakelock and socket open continuously. |
| **Free-Tier Terms & Pricing** | **100% Free on Spark Plan:** $0.00 cost per message, unlimited volume, no credit card required. | Free (uses your own server bandwidth). |
| **Complexity** | Requires Firebase project setup and `google-services.json`. | Simple socket code, but complex Android background service handling. |

> [!TIP]
> **Recommended Hybrid Notification Strategy:**  
> - **In-App (Foreground):** WebSocket / SSE delivers instant sub-second chat tokens and live progress updates.  
> - **Out-of-App (Background / Locked):** FastAPI sends FCM high-priority data messages to wake the app and pop a native notification (*"Swiggy application ready for review"* or *"Question: What is your notice period?"*).

---

## 5. React Native Android Application Architecture

Yasar already has React Native expertise. The app will be built using a **React Native Development Build** (Expo bare workflow / `npx expo run:android`), giving full access to native Android intent filters and background services while keeping React productivity.

### 5.1 Screen Hierarchy & Flows

```
Navigation Stack
├── MainTabNavigator
│   ├── ChatScreen (Voice + Text Assistant)
│   ├── JobsQueueScreen (Job cards, match scores, filters)
│   └── SettingsScreen (Backend URL, Token, Audio prefs)
└── Modals / Detail Stacks
    ├── JobDetailScreen (Extracted requirements, match analysis)
    ├── QuestionPromptModal (Pop-up voice/text answering)
    └── ReviewAndApproveScreen (Full field review, Approve/Reject buttons)
```

```mermaid
stateDiagram-v2
    [*] --> IdleChat: App Open
    IdleChat --> LiveVoiceSession: Tap Mic Button
    LiveVoiceSession --> IdleChat: End Speech
    
    [*] --> ShareTarget: External App Share
    ShareTarget --> QueuedConfirmation: URL Accepted
    QueuedConfirmation --> JobsQueueScreen: View Queue
    
    JobsQueueScreen --> JobDetailScreen: Select Job
    JobsQueueScreen --> ReviewAndApproveScreen: Status: AWAITING_CONFIRMATION
    ReviewAndApproveScreen --> FinalSubmitted: Tap "Approve & Submit"
    ReviewAndApproveScreen --> ManualReview: Tap "Reject"
```

### 5.2 Screen Specifications
1. **Chat & Voice Screen:**
   - Conversation history list with clean bubble styling.
   - Streaming text renderer (word-by-word fade-in).
   - Prominent microphone button with pulsing volume meter.
   - Spoken TTS playback toggle (mute/unmute spoken voice).
2. **Jobs Queue Screen:**
   - Filterable list: `All`, `Action Required`, `Completed`.
   - Card layout: Company Logo/Name, Role Title, Match Badge (e.g., `85% Match`), Status Chip.
   - Tap card to open detail view or approval sheet.
3. **Question Prompt Modal:**
   - Triggered when laptop agent encounters low-confidence field ($<0.85$).
   - Displays exact question text from portal.
   - Quick-answer chips (e.g. `"30 days"`, `"Immediate"`, `"Negotiable"`).
   - Audio input button to dictate the answer.
   - Checkbox: *"Remember this answer for future forms"*.
4. **Review & Approve Screen:**
   - High-contrast structured table listing **every single filled value** (Name, Phone, Email, Experience, CTC, Resume Attached).
   - Prominent green **"Approve & Submit"** button (triggers confirmation).
   - Secondary orange **"Keep Open on Laptop"** button (leaves form for manual completion).
5. **Settings Screen:**
   - Server URL configuration (`https://...`).
   - Secret Token input with show/hide toggle.
   - Connection status indicator (Backend health + Laptop Agent online status).

### 5.3 Android Share Target Flow (`ACTION_SEND`)
1. In `android/app/src/main/AndroidManifest.xml`:
   ```xml
   <intent-filter>
       <action android:name="android.intent.action.SEND" />
       <category android:name="android.intent.category.DEFAULT" />
       <data android:mimeType="text/plain" />
   </intent-filter>
   ```
2. When Yasar shares a link from LinkedIn, Chrome, or Naukri to Alfred:
   - React Native app opens immediately in a lightweight overlay modal.
   - Regex parser extracts the target HTTP(S) URL from the intent payload.
   - A confirmation toast appears: *"Queue to Alfred?"* with a single tap **"Queue"** button.
   - Calls `POST /api/v1/jobs/queue` in background and dismisses.

---

## 6. Security & Data Boundary Definition

Strict boundaries guarantee that sensitive personal documents and browser credentials never leave the laptop:

```
┌───────────────────────────────────────────────────────────┐
│                      DATA BOUNDARIES                      │
├─────────────────────────────┬─────────────────────────────┤
│   ALLOWED OVER THE NETWORK   │    NEVER LEAVES LAPTOP      │
│     (Mobile <-> Cloud)      │      (STRICTLY LOCAL)       │
├─────────────────────────────┼─────────────────────────────┤
│ • Job URLs                  │ • profile.json (Raw facts)  │
│ • Field labels & prompts    │ • Resume PDFs               │
│ • Short user answers        │ • Browser cookies & history │
│ • Match score percentages   │ • Saved passwords & tokens  │
│ • Role title & Company name │ • Full page raw HTML/DOM    │
│ • State lifecycle events    │ • Personal address details  │
└─────────────────────────────┴─────────────────────────────┘
```

### Security Measures:
- **Token Security on Device:** Secret token stored using Android Keystore via `react-native-keychain` (encrypted at rest).
- **Transport Security:** All traffic strictly over TLS 1.3 (`https://` and `wss://`). Plaintext HTTP/WS rejected.
- **Payload Sanitization:** Form field mapping sends only the label string (e.g. `"Phone Number"`) to the cloud; the real phone number is merged locally on the laptop.

---

## 7. Phased Implementation Plan & Test Strategy

```mermaid
gantt
    title Backend & Mobile Phased Rollout
    dateFormat  X
    axisFormat Phase %x
    section Backend
    B1: FastAPI Core & Secure WebSocket Bridge : 0, 1
    B2: Persistent Queue & SSE Streaming       : 1, 2
    section Mobile
    M1: React Native App Skeleton & Auth       : 2, 3
    M2: Android Share Target & Chat UI         : 3, 4
    section Integration
    I1: End-to-End Pipeline & Notifications    : 4, 5
```

### Phase B1: FastAPI Core & Secure WebSocket Bridge
- **Deliverables:** Basic FastAPI service, secret token middleware, rate limiter, and WebSocket connection hub for laptop agent.
- **Test Strategy:** Automated unit tests using `pytest` and `httpx.AsyncClient`. Test token validation, rate limit triggering, and mock agent WebSocket connect/disconnect cycles.

### Phase B2: Persistent Queue & SSE Streaming Chat
- **Deliverables:** SQLite/PostgreSQL `jobs` table, `POST /jobs/queue` endpoint, SSE streaming `/chat/stream` wired to existing `brain.py` LLM cascade.
- **Test Strategy:** Test job state transitions, queue ordering, and SSE stream formatting with simulated network interrupts.

### Phase M1: React Native App Skeleton & Auth
- **Deliverables:** React Native development build with navigation, secure token storage, and backend status check.
- **Test Strategy:** Mock server testing in Jest for token storage, navigation state, and network retry logic.

### Phase M2: Android Share Target & Chat UI
- **Deliverables:** Native Android `ACTION_SEND` intent receiver, chat message streaming UI, voice recorder hook.
- **Test Strategy:** Real device testing: share links from Chrome and LinkedIn app into Alfred; verify payload extraction.

### Phase I1: End-to-End Pipeline & Notifications
- **Deliverables:** Integrate FCM notifications, laptop agent auto-reconnect, and mobile review-and-approve screen.
- **Test Strategy:** End-to-end integration test: share link on phone $\rightarrow$ laptop opens page in sandbox $\rightarrow$ mobile prompts question $\rightarrow$ user answers $\rightarrow$ mobile shows approval screen.

---

## 8. Honest Risk Analysis & Mitigations

| Risk | Cause / Impact | Concrete Mitigation |
| :--- | :--- | :--- |
| **Android Background Killing (Doze Mode)** | Android terminates WebSocket connections when the screen is off to conserve battery. Mobile misses urgent questions. | Use **FCM high-priority data notifications** to wake the device instead of relying on continuous background WebSockets. |
| **Free Tier Backend Sleep / Spin-Down** | Free web hosting services (e.g. Render/Koyeb free tier) spin down after 15 minutes of inactivity, causing 50s cold starts. | Host backend on an **always-on instance** (such as Oracle Cloud Free Tier 24/7 ARM VM, or a minimal $3/mo VPS) or ping endpoint every 10 minutes via cron. |
| **Laptop Closed / Asleep** | When Yasar's laptop lid is closed, the laptop agent is completely suspended; jobs cannot be processed. | Backend acts as an asynchronous buffer. Mobile UI clearly displays: *"Laptop Agent: Offline (Queued for next wake)"*. Jobs process automatically when laptop opens. |
| **Network Interruption During Form Filling** | Wi-Fi drops while Playwright is mid-form on the laptop. | Form filling is atomic per field; if disconnected, Playwright halts, preserves the active tab, and prompts Yasar rather than corrupting state. |

---

## 9. Open Questions for Yasar

Before authoring code for the backend and mobile modules:

1. **Backend Hosting Environment:**
   - Where would you prefer to run the FastAPI backend?
     - *Option A:* Oracle Cloud Always-Free Tier (4 ARM cores, 24 GB RAM, 24/7 free compute).
     - *Option B:* Cheap self-managed VPS (e.g. Hetzner / DigitalOcean ~$4/mo).
     - *Option C:* Local network / Tailscale only (runs directly on your laptop or home server, zero cloud hosting).
2. **Audio Processing on Mobile:**
   - On Android, would you prefer using the phone's native Google Speech Recognizer for voice input (fast, offline, free), or streaming raw audio chunks to the backend?
3. **Notification Prompt Style:**
   - When a job question arrives on your phone, do you prefer a heads-up notification with quick action buttons directly in the notification bar (e.g., `[30 Days]`, `[Immediate]`), or opening the full app modal?

---

*End of Design Document. Awaiting user feedback before proceeding.*
