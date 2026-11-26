# Job Application Assistant: Architecture & System Design

> **Document Status:** PROPOSED / DESIGN ONLY (No implementation code until approved)  
> **Target System:** Alfred Voice Assistant (Windows Laptop Agent + FastAPI Backend + Android Client)  
> **Author:** Antigravity (Google DeepMind Agent)  
> **Reference:** `docs/PROJECT_BRIEF.md`

---

## 1. Executive Summary & Vision

In alignment with **Alfred's Project Brief**, Alfred acts as a personal, capable friend to the user (Yasar)—handling real-world tasks with safety, privacy, and voice-first interaction. 

The **Job Application Assistant** automates the repetitive, tedious parts of job hunting: opening application links, reading job requirements, matching them against Yasar's verified background, filling complex multi-step application forms, and presenting a concise spoken summary.

Crucially, it adheres to Alfred’s core safety tenets:
- **Zero Hallucination Policy:** Alfred **never** guesses or invents work experience, metrics, or credentials. Any unknown question is asked to Yasar directly by voice and stored permanently in `profile.json`.
- **Absolute Human Confirmation:** Alfred will **never** click "Submit" automatically. Every submission requires an explicit, spoken confirmation within a 15-second window.
- **Strict Profile Isolation:** Automated browsing runs in a separate, sandboxed Chrome profile completely segregated from Yasar's personal browsing history, cookies, and saved passwords.

```mermaid
flowchart TD
    A["Job Link Received\n(Voice or Android Share)"] --> B["Playwright Engine\n(Dedicated Sandbox Profile)"]
    B --> C["Extract Job Description\n& Form Fields"]
    C --> D["Deterministic Matcher\n(profile.json + resumes/)"]
    D -->|"Field Missing in profile.json"| E["Voice Prompt to User:\n'What should I answer for X?'"]
    E -->|"Spoken Answer"| F["Update profile.json\n& Continue Filling"]
    D -->|"All Fields Resolved"| G["Fill Form & Upload PDF Resume"]
    G --> H["Read Spoken Summary to User\n(Role, Company, Key Fields)"]
    H --> I{"Spoken Confirmation:\n'Submit this application?'"}
    I -->|"Explicit 'Submit' / 'Yes' (15s)"| J["Submit Application & Log Audit Entry"]
    I -->|"Cancel / Timeout / No"| K["Leave Form Filled for Manual Review"]
```

---

## 2. Browser Automation & Profile Isolation (Playwright Engine)

### 2.1 Profile Isolation Architecture
Personal web browsers contain banking sessions, personal email, autofill data, and saved passwords. Allowing an automated script or LLM agent to touch the personal profile violates Hard Rule 8 (Privacy) and Hard Rule 1 (Safety).

```
C:\Users\acer\
├── AppData\Local\Google\Chrome\User Data\               <-- PERSONAL CHROME (OFF LIMITS)
│   ├── Default\ (Personal logins, history, passwords)
└── .alfred\
    └── browser_profiles\
        └── job_assistant\                              <-- DEDICATED SANDBOX PROFILE
            ├── Default\ (Job board cookies, applicant sessions)
            └── Local State
```

### 2.2 Playwright Configuration Parameters
- **Engine:** Python `playwright.async_api` using `launch_persistent_context`.
- **User Data Directory:** `~/.alfred/browser_profiles/job_assistant` (isolated dedicated directory).
- **Execution Mode:** Visible browser window (`headless=False`) by default so Yasar can visually watch Alfred fill the form on his laptop screen in real time.
- **Anti-Bot Hygiene:**
  - Launch args: `['--disable-blink-features=AutomationControlled', '--no-default-browser-check']`
  - Realistic user-agent string and viewport dimensions (`1920x1080`).
  - Humanized keystroke jitter (30ms–90ms random delays) and natural click mechanics.
- **Crash Recovery & Lock Handling:** Persistent contexts lock the user data directory. The engine checks for stale `.lock` or singleton process IDs before launching, preventing orphaned instances.

---

## 3. Data Source of Truth & Zero-Hallucination Policy

### 3.1 Data Architecture
All factual data comes from two local directories inside Alfred's workspace:
1. `data/profile.json`: Structured personal and professional facts.
2. `data/resumes/`: Tailored PDF resumes.

```
data/
├── profile.json
└── resumes/
    ├── Yasar_FullStack_Resume.pdf
    ├── Yasar_Backend_Python_Resume.pdf
    └── Yasar_AI_Systems_Resume.pdf
```

### 3.2 `profile.json` Schema Specification
```json
{
  "personal": {
    "legal_first_name": "Yasar",
    "legal_last_name": "A",
    "preferred_name": "Yasar",
    "email": "yasar@example.com",
    "phone": "+91-XXXXXXXXXX",
    "country_code": "+91",
    "address": {
      "city": "Chennai",
      "state": "Tamil Nadu",
      "country": "India",
      "postal_code": "600001"
    },
    "links": {
      "linkedin": "https://linkedin.com/in/yasar",
      "github": "https://github.com/yasar",
      "portfolio": "https://yasar.dev"
    }
  },
  "work_authorization": {
    "legally_authorized_to_work_in_country": true,
    "requires_sponsorship_now_or_future": false,
    "country_of_citizenship": "India",
    "notice_period_days": 30
  },
  "demographics": {
    "gender": "Decline to self-identify",
    "veteran_status": "I am not a veteran",
    "disability_status": "I do not have a disability"
  },
  "compensation": {
    "currency": "INR",
    "desired_annual_salary": "Negotiable",
    "minimum_annual_salary": "1200000"
  },
  "education": [
    {
      "institution": "University Name",
      "degree": "Bachelor of Technology",
      "field_of_study": "Computer Science",
      "start_year": 2020,
      "end_year": 2024
    }
  ],
  "experience_summary": {
    "total_years_experience": 2,
    "primary_skills": ["Python", "FastAPI", "React", "PostgreSQL", "Playwright", "Docker"],
    "recent_title": "Software Engineer"
  },
  "custom_answers_archive": {
    "how many years of python experience do you have?": "2",
    "are you comfortable working in a hybrid model?": "Yes",
    "what is your current notice period?": "30 days"
  }
}
```

### 3.3 Zero-Hallucination Voice Resolution Flow
When an ATS form poses an unfamiliar question (e.g. *"Have you used Kubernetes in production?"* or *"What is your expected CTC?"*):
1. The engine searches `profile.json` and `custom_answers_archive` using normalized string similarity.
2. If match confidence is below 85%:
   - Alfred pauses Playwright automation.
   - Alfred interrupts via voice: *"Yasar, the application is asking: 'Have you used Kubernetes in production?' How should I answer?"*
   - Alfred listens to Yasar's spoken answer via Google STT.
   - Alfred confirms: *"Got it, answering: '1 year of staging experience'. Should I remember this for future jobs?"*
   - If confirmed, Alfred updates `custom_answers_archive` in `profile.json` and resumes filling.
3. Under **no circumstances** does the cloud LLM invent project experience, degrees, or years.

---

## 4. End-to-End Application Workflow

```mermaid
sequenceDiagram
    autonumber
    actor User as Yasar (Voice)
    participant Jar as Alfred Voice Loop (jarvis.py)
    participant Engine as Playwright Job Engine
    participant Brain as Gemini Brain (Field Mapping)
    participant Web as Target Job Page (ATS)

    User->>Jar: "Hey Alfred, apply to this job link"
    Jar->>Engine: launch_application(url)
    Engine->>Web: Navigate to URL in Sandbox Chrome
    Web-->>Engine: Render Job Page
    Engine->>Engine: Extract Job Title, Company, Description
    Engine->>Brain: Extract Form Inputs (Clean Label List)
    Brain-->>Engine: Form Schema Map (Deterministic keys)
    
    loop For each form input
        alt Field found in profile.json
            Engine->>Web: Fill field (human typing simulation)
        else Field missing
            Engine->>Jar: Request User Input(question_text)
            Jar->>User: Spoken prompt: "The form asks: [Question]. What should I say?"
            User->>Jar: Spoken reply: "[Answer]"
            Jar->>Engine: Return answer & save to profile.json
            Engine->>Web: Fill field with spoken answer
        end
    end

    Engine->>Web: Upload best matching resume PDF
    Engine->>Jar: Form filling complete (summary payload)
    Jar->>User: Spoken Summary: "I filled the application for Software Engineer at Stripe. Attached your Backend resume. Ready to submit?"
    
    alt User says "Submit" within 15 seconds
        User->>Jar: "Submit"
        Jar->>Engine: click_submit_button()
        Engine->>Web: Click Submit
        Web-->>Engine: Confirmation Page
        Engine->>Jar: Application successfully submitted
        Jar->>User: "Application submitted. Saved confirmation screenshot to your logs."
    else User cancels or times out
        User->>Jar: "Cancel" / "Wait" / (Silence > 15s)
        Jar->>Engine: abort_submission()
        Jar->>User: "I left the form filled on your screen. You can review and submit it yourself."
    end
```

### 4.1 Spoken Summary Standards
To keep responses voice-friendly, Alfred never recites bulleted lists or raw JSON. Alfred speaks a maximum of 3 crisp sentences:
> *"I've filled out your application for Backend Engineer at Acme Corp. I attached your Python Systems resume and answered 3 screening questions from your profile. Say 'submit' to send it, or 'cancel' to review it yourself."*

---

## 5. Site Feasibility & Risk Analysis

Job portals vary widely in complexity, anti-automation protections, and terms of service.

| Job Portal Category | Platform Examples | Feasibility Rating | Typical Flow & Technical Strategy | Anti-Bot & ToS Risks |
| :--- | :--- | :--- | :--- | :--- |
| **Direct Modern ATS (Candidate Friendly)** | **Greenhouse, Lever, Ashby, BambooHR** | **EXCELLENT (Primary Target)** | Clean semantic HTML forms (`<input name="email">`), single or 2-page flow, direct file `<input type="file">`, no login required. | Low risk. No forced authentication. Strictly candidate-side form filling. |
| **Aggregator Quick Apply** | **LinkedIn Easy Apply, Indeed Quick Apply** | **MODERATE** | Requires pre-existing login session. Supported if Yasar logs into LinkedIn once inside the dedicated sandbox profile. Multi-step modal dialogues. | **High ToS Risk:** LinkedIn strictly prohibits scraping and automation in its User Agreement. Automated clicking may trigger account restriction. Must run throttled and transparently. |
| **Enterprise Legacy Portals** | **Workday, Taleo, SAP SuccessFactors** | **POOR / HIGH FRICTION** | Requires creating a unique username/password for *every single company*. Dynamic nested iframes, custom canvas/shadow-DOM pickers, brittle multi-step wizards. | High failure rate. Anti-bot heuristics (Incapsula/Akamai). High maintenance cost for selectors. |
| **Custom Corporate Sites** | Google Careers, Apple Jobs, Amazon Jobs | **POOR** | Proprietary OAuth, multi-factor authentication, complex custom frontends. | Not recommended for fully automated filling; better suited for "open page and auto-paste profile data" mode. |

### 5.1 Handling CAPTCHAs & Security Checkpoints
In strict adherence to Antigravity guidelines and Hard Rule 1:
- Alfred **never** attempts to bypass, script, or solve CAPTCHAs (Cloudflare Turnstile, reCAPTCHA, hCaptcha).
- When a challenge is detected on the page:
  1. Playwright pauses navigation.
  2. Alfred speaks: *"A security check appeared on the screen. Please solve it in the Chrome window and tell me when you're through."*
  3. Alfred waits for DOM change indicating the checkpoint cleared before proceeding.

---

## 6. Test Plan & Quality Assurance

### 6.1 Automated Test Suite (Local Fake Application Forms)
To satisfy Hard Rule 9 (tests never execute real external actions), we will build a local test server (`tests/mock_ats_server.py`) serving static HTML test fixtures:

```
tests/fixtures/ats/
├── 01_single_page_greenhouse.html     <-- Standard text, email, file upload, dropdown
├── 02_multi_step_wizard.html          <-- Step 1 (Contact) -> Step 2 (Experience) -> Step 3 (Review)
├── 03_dynamic_conditional_form.html   <-- Checking "Sponsorship" exposes visa type input
├── 04_unknown_questions_form.html     <-- Contains custom questions NOT in profile.json
└── 05_captcha_simulation.html         <-- Simulates bot challenge checkpoint
```

#### Key Automated Assertions:
1. `test_form_fills_contact_information_accurately()`
2. `test_unknown_question_triggers_voice_prompt_and_pauses()`
3. `test_submit_button_is_never_clicked_without_confirmation()`
4. `test_resume_file_is_attached_from_local_folder()`
5. `test_captcha_detected_yields_spoken_help_alert()`

### 6.2 Manual Real-World Checklist (Fill-Only Mode)
Before enabling submission, 10 real job application links will be executed with the flag `--dry-run` (`fill_only=True`), which visually fills the form and disables the final `<button type="submit">`:

| # | Company / ATS | Portal Type | Test Objective | Expected Behavior |
| :--- | :--- | :--- | :--- | :--- |
| 1 | GitLab (Greenhouse) | Greenhouse standard | File upload + custom dropdowns | Complete fill; resume attached; stops at review |
| 2 | Figma (Greenhouse) | Greenhouse modern | Custom demographic selections | Maps demographics or selects "Decline" |
| 3 | Stripe (Internal/Custom) | Custom modern ATS | Complex address autocompletion | Fills text fields without triggering errors |
| 4 | Netflix (Lever) | Lever standard | Single page long-form | Maps all fields cleanly; stops before submit |
| 5 | Postman (Lever) | Lever custom questions | Open-ended text areas | Fills known answers; asks user for unknown |
| 6 | Linear (Ashby) | Ashby modern | High-speed React SPA | Waits for dynamic components to mount |
| 7 | Ramp (Ashby) | Ashby screening | Number inputs (salary, notice) | Formats numeric inputs properly |
| 8 | Automattic (Workday Demo)| Workday | Account login requirement | Pauses and alerts user that login is required |
| 9 | Local Tech Startup | Google Forms | Generic form structure | Fills matching text fields safely |
| 10 | Target Company Job | LinkedIn Easy Apply | Multi-step modal dialog | Steps through slides; halts at final submit |

---

## 7. Android Mobile Integration (Share-to-Alfred Flow)

The long-term vision in `PROJECT_BRIEF.md` connects Yasar's Android phone to the laptop agent via a FastAPI backend.

```mermaid
sequenceDiagram
    autonumber
    actor Yasar as Yasar (on Android Phone)
    participant Chrome as Mobile Chrome / LinkedIn App
    participant AlfredApp as Alfred Android App
    participant Backend as FastAPI Backend (Cloud/VPS)
    participant Laptop as Laptop Agent (Windows)

    Yasar->>Chrome: Browsing job posting
    Yasar->>Chrome: Taps "Share" -> Selects "Alfred"
    Chrome->>AlfredApp: Sends Intent (ACTION_SEND, text/plain URL)
    AlfredApp->>AlfredApp: Extract job URL
    AlfredApp->>Backend: POST /api/v1/jobs/queue {url: "..."}
    Backend-->>AlfredApp: 200 OK (Queued in SQLite)
    
    Note over Backend,Laptop: Secure WebSocket / Outward Tunnel
    Backend->>Laptop: Push job task: {id: 42, url: "..."}
    Laptop->>Laptop: Alfred checks if user is at laptop
    Laptop->>Yasar: Spoken voice alert: "Yasar, I received a job posting for Stripe from your phone. Should I fill it out?"
```

### 7.1 Android Implementation Details
- **Android Intent Filter:** Register an `IntentFilter` in the Android manifest for `android.intent.action.SEND` with mime type `text/plain`.
- **Background Queue:** The FastAPI backend holds a `jobs_queue` table with states: `PENDING`, `PROCESSING`, `AWAITING_CONFIRMATION`, `COMPLETED`, `FAILED`.
- **Laptop Connectivity:** The laptop agent maintains an outward-only WebSocket connection to the FastAPI backend over a private WireGuard or Cloudflare Tunnel (no open inbound laptop ports).

---

## 8. Open-Source Browser-Agent Libraries vs. Custom Engine

We evaluated the top open-source browser automation frameworks against a custom-tailored engine for Alfred:

| Evaluation Criteria | **Browser-Use** (`browser-use`) | **Stagehand** (`browserbase/stagehand`) | **LaVague** (`lavague`) | **Alfred Custom Engine (Playwright)** |
| :--- | :--- | :--- | :--- | :--- |
| **Language & Ecosystem** | Python (Native) | TypeScript first (Python wrapper in beta) | Python (Native) | Python 3.12 (Direct `playwright`) |
| **Architecture** | Vision + DOM -> LLM generates multi-step browser actions | Semantic selectors (`act`, `observe`, `extract`) | Large Action Model (World Model + Action Engine) | Deterministic DOM Extraction -> LLM Schema Mapping -> Typed Playwright Actions |
| **Token Cost & Latency** | **Extremely High** (sends full screenshot + DOM tree on every step; 10k–30k tokens per form) | **Medium** (Hybrid accessibility tree trimming) | **High** (Sends screenshots/DOM chunks via RAG) | **Very Low** (<1,500 tokens total per application) |
| **Reliability & Determinism** | Low (autonomous click hallucinations; may wander off page) | Moderate (good selector recovery, but wrapper latency) | Low (experimental, frequent breaking changes) | **High** (Deterministic field filling, strict schema validation) |
| **Safety & Confirmation Gate** | Difficult to intercept before final submit button click | Possible via step hooks, but awkward | Hard to intercept atomic actions | **Native** (Hard separation between `fill_form()` and `submit_form()`) |
| **Local Profile Sandboxing** | Supported via Playwright context | Relies on Browserbase cloud or custom driver | Supported | **Direct Native Support** (`launch_persistent_context`) |
| **Maintenance & Weight** | Very active, but heavy dependency tree (LangChain, PydanticAI) | Active, but primary focus is TS & Browserbase cloud | Moderate activity; unstable API | Zero extra dependencies beyond `playwright` |

> [!TIP]
> **Architectural Recommendation: Alfred Custom Playwright Engine**  
> Form filling is not an open-ended exploration problem; it is a **structured mapping problem**. Using an unconstrained agent like `browser-use` risks costly token bills, slow execution, and unpredictable clicks. A custom engine built directly on Playwright guarantees 100% determinism, minimal token costs, and strict compliance with Alfred's safety rules.

---

## 9. Privacy, Security & Cloud Data Minimization

When sending web page data to cloud models (Gemini/Groq), we must adhere to Hard Rule 8: **minimize data and never leak sensitive personal content**.

### 9.1 Accessibility Tree Trimming (What is sent vs what is pruned)
Raw web pages typically contain 500KB–2MB of HTML, tracking pixels, navigation headers, and SVGs. Alfred never sends raw HTML to the cloud.

```
[Raw Web Page (1.5 MB HTML)]
       │
       ▼  (Local Playwright DOM Parser)
[Filtered Accessibility Tree (2 KB JSON)]
       ├── Form inputs: id, name, label, type, options
       └── Job text: title, company, requirements snippet
       │
       ▼  (Sent to Gemini API)
[Cloud LLM maps: form_label -> profile_key]
```

#### Pruning Rules:
1. **Strip All Scripts & Styles:** Remove `<script>`, `<style>`, `<noscript>`, `<iframe>`, and SVG paths.
2. **Remove Tracking & Cookie Banners:** Omit elements with classes containing `cookie`, `banner`, `ad`, `header`, `footer`.
3. **Extract Form Controls Only:** Target only `<input>`, `<textarea>`, `<select>`, and their associated `<label>` text.
4. **PII Masking:** When resolving field mappings with the LLM, send only the **form field labels** (e.g. *"What profile field maps to 'Phone Number'?"*), **not** Yasar's actual phone number or personal address. The real value is injected **locally** by Python code.

---

## 10. Open Questions & Architectural Decisions

Before moving from Design to Implementation, the following design decisions require Yasar's explicit preference:

1. **Cover Letter Strategy:**
   - *Option A:* Never submit cover letters unless strictly mandatory.
   - *Option B:* If mandatory, have Alfred generate a tailored 3-paragraph plain text letter based on `profile.json` and the job description, reading a 1-sentence synopsis to Yasar before attaching.
2. **Salary Expectations Default:**
   - When an application demands a numeric figure for *"Desired Salary"*, should Alfred use a fixed numeric baseline from `profile.json` (e.g. `1200000`), or ask Yasar by voice every time?
3. **Resume Selection Strategy:**
   - If Yasar has multiple resumes in `data/resumes/` (e.g. Backend vs Full Stack vs AI), should Alfred automatically select the best match using keyword overlap, or announce the choice during the spoken summary (e.g. *"I picked your Backend Python resume. Okay?"*)?
4. **Browser Visibility:**
   - Do you prefer the Chrome window to pop up in the foreground so you can watch Alfred type, or should it run on a secondary virtual desktop / background window?
5. **Handling Mandatory Diversity & Demographic Surveys:**
   - Most US/Global ATS forms have mandatory EEO/Demographic sections (Gender, Race, Disability, Veteran). Should the design enforce selecting *"I decline to self-identify"* across all surveys by default?

---

*End of Design Document. Awaiting user feedback and approval before Phase 2 or code authoring.*
