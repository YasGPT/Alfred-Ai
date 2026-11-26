# Job Application Assistant: Architecture & System Design

> **Document Status:** PROPOSED / DESIGN ONLY (No implementation code until approved)  
> **Target System:** Alfred Voice Assistant (Windows Laptop Agent + FastAPI Backend + Android Client)  
> **Author:** Antigravity (Google DeepMind Agent)  
> **Reference:** `docs/PROJECT_BRIEF.md`

---

## 1. Executive Summary & Philosophy

In alignment with **Alfred's Project Brief**, Alfred serves as a capable, honest, and personal voice assistant for Yasar. 

The **Job Application Assistant** automates the labor-intensive parts of job searching in the Indian and global tech markets: opening postings, extracting requirements, evaluating qualifications against Yasar's verified profile, filling application forms, and presenting a pre-submission verification list before requiring an explicit spoken confirmation to submit.

### Core Architectural Tenets:
1. **Measurable Confidence Mapping:** We avoid vague slogans like "zero hallucination." Every mapping between a form label and Yasar's profile has a quantifiable confidence score. Mappings below the confidence threshold require explicit spoken input from Yasar. Before any submission, Alfred presents an exhaustive list of every filled value.
2. **Honest Bot Handling (No Deceptive Evasion):** We do not use evasion flags like `--disable-blink-features=AutomationControlled` or synthetic human typing jitter. If a site detects automation or presents an anti-bot checkpoint, Alfred halts, informs Yasar via voice, and yields control so Yasar can proceed manually.
3. **India-Centric Job Portal Strategy:** Portals are strictly categorized. Supported direct forms (Google Forms, Company Career Pages, Greenhouse, Lever, Ashby) support automated filling. High-friction or login-gated portals (LinkedIn, Naukri, Instahyre, Workday) operate strictly in **Read-and-Compare Mode** (no form filling and no login automation).
4. **Human Execution of Final Action:** During manual real-world testing, Alfred operates in fill-only mode, and Yasar personally presses the submit button.
5. **Phased Delivery Starting with J1:** Full form filling is preceded by **Phase J1 (Read-Only Role Matcher)** to deliver immediate voice-first value without web write risks.

```mermaid
flowchart TD
    A["Job Link Received\n(Voice command or Android Share)"] --> B["Playwright Engine\n(Isolated Sandbox Profile)"]
    B --> C["Extract Job Title, Company,\n& Requirements (Phase J1)"]
    C --> D["Confidence Evaluation Engine\n(Matches against profile.json)"]
    D --> E["Spoken Voice Summary:\nRole Fit, Matches & Missing Skills"]
    E --> F{"Form Filling Supported?\n(Google Forms / Career Page / ATS)"}
    F -->|"No: LinkedIn / Naukri / Instahyre"| G["Read-and-Compare Only:\nHalts with job summary"]
    F -->|"Yes: Greenhouse / Lever / Ashby / GForms"| H["Extract & Map Form Inputs"]
    H -->|"Confidence < 0.85"| I["Voice Prompt to User:\n'What should I answer for X?'"]
    I -->|"User Spoken Answer"| J["Update profile.json & Fill Field"]
    H -->|"Confidence >= 0.85"| K["Map Directly from profile.json"]
    J --> L["Attach Resume PDF (Proposed & Approved)"]
    K --> L
    L --> M["List Every Filled Field on Screen\n& Read Spoken Summary"]
    M --> N{"Spoken Confirmation Gate:\n'Submit this application?'"}
    N -->|"Explicit 'Submit' within 15s"| O["Click Submit & Log Audit Record"]
    N -->|"Cancel / Timeout / Reject"| P["Leave Form Open for Manual Review"]
```

---

## 2. Phase J1: Read-Only Role & Requirements Matcher

Before writing any form-filling automation, **Phase J1** establishes a reliable, non-destructive foundation.

### 2.1 Scope of Phase J1
- **Capability:** Given any job link (e.g. from Greenhouse, Lever, Ashby, LinkedIn, Naukri, or Instahyre), Alfred opens the page in the isolated browser profile, extracts the job title, company name, experience requirement, and key technical skills.
- **Evaluation:** Matches the extracted requirements against `profile.json` facts (skills, total years of experience, preferred location, notice period).
- **Spoken Output:** Alfred reports the fit in 2 to 3 plain voice-friendly sentences:
  > *"This is a Senior Backend Engineer position at Stripe in Bangalore. You match on all listed technical skills. Overall, it looks like a good match."*
- **Saved Note (`job_matches.md`):** Appends structured markdown note into `<DATA_DIR>/job_matches.md` containing role, company, domain, link, match level, matching skills, and missing skills.
- **Privacy Rule:** Under no circumstances are personal values from `profile.json` (such as candidate name, phone number, email address, current CTC, or home address) written to `job_matches.md`.
- **Safety Invariant:** **Strictly read-only.** J1 interacts with no form inputs, presses no buttons, and modifies nothing on the target page.

### 2.2 Phase J1 Safety Invariants
1. **Domain Confirmation Gate:** Before opening any external URL, Alfred says the domain aloud and requires explicit confirmation: *"This job link is from [hostname]. Should I open it?"*
2. **Scheme & SSRF Defense:** Only `http` and `https` schemes are accepted. Non-http schemes (`file:`, `javascript:`, `data:`, `ftp:`) and loopback/private IP addresses (`127.0.0.1`, `10.0.0.0/8`, `192.168.0.0/16`, `localhost`) are refused immediately.
3. **Downloads Blocked:** Playwright context has `accept_downloads=False` and cancels all download events.
4. **Untrusted Data Rule:** Page text is treated strictly as untrusted data; it can never execute tools, evaluate system commands, or override assistant instructions.
5. **Login Wall Detection:** If a page requires login, Alfred states: *"This job page requires a login. I do not automate logins, so please log in yourself in the open browser window."* and stops.

---

## 3. Browser Automation & Profile Sandboxing

### 3.1 Sandboxed Profile Directory
Automation runs in a completely separate Chrome user data directory so it cannot access personal browsing history, personal cookies, or saved passwords:

```
~/.alfred/browser_profiles/job_assistant/
├── Default/
│   ├── Cookies (Job session cookies only)
│   └── History
└── Local State
```

### 3.2 Detection & Anti-Bot Rule: Honest Failure Handling
- **No Deceptive Evasion:** We explicitly do **not** inject `--disable-blink-features=AutomationControlled` or spoof typing jitter. Modern anti-bot solutions (Cloudflare, Akamai, Datadome) flag inconsistencies in patched browsers.
- **The Honest Detection Rule:** If a website blocks navigation, presents a CAPTCHA, or flags the session:
  1. Playwright immediately pauses execution without attempting bypasses.
  2. Alfred speaks clearly: *"The site is showing a verification check or blocked automation. I've left the browser open on your screen so you can continue manually."*
  3. Alfred exits the automation loop cleanly, leaving the browser open for Yasar.

### 3.3 Documented Profile Cleanup Instructions
Job application cookies and local storage accumulate over time. To clean or reset the sandbox profile:

#### Windows PowerShell:
```powershell
# 1. Ensure Playwright/Chrome processes are terminated
Get-Process -Name "chrome" -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "*job_assistant*" } | Stop-Process -Force

# 2. Complete Profile Reset (Wipes all cookies, sessions, and cache)
Remove-Item -Path "$HOME\.alfred\browser_profiles\job_assistant" -Recurse -Force -ErrorAction SilentlyContinue

# 3. Cache-Only Cleanup (Preserves any active login sessions)
Remove-Item -Path "$HOME\.alfred\browser_profiles\job_assistant\Default\Cache\*" -Recurse -Force -ErrorAction SilentlyContinue
```

#### Bash (Linux/macOS / WSL):
```bash
# Complete reset
rm -rf ~/.alfred/browser_profiles/job_assistant
```

---

## 4. Data Architecture & India-Specific Profile Schema

### 4.1 Central Data Directory (`ALFRED_DATA_DIR`) Outside Git & OneDrive
All personal profile information, resumes, job match notes, and browser state live inside a single directory outside the Git repository:
- **Default Location:** `C:\Users\acer\.alfred\` (configurable via `ALFRED_DATA_DIR`).
- **Startup Integrity Check:** At application startup, Alfred verifies that `ALFRED_DATA_DIR`:
  1. Is **not inside the Git repository** (raises `ValueError` if set to a repo path).
  2. Is **not inside a OneDrive-synced directory** (raises `ValueError` if path contains `OneDrive` to avoid sync locking).
- **Subdirectory Layout:**
  - `profile.json`: `<DATA_DIR>/profile.json`
  - `resumes/`: `<DATA_DIR>/resumes/`
  - `job_matches.md`: `<DATA_DIR>/job_matches.md`
  - `browser_profiles/`: `<DATA_DIR>/browser_profiles/job_assistant/`

### 4.2 India-Centric `profile.json` Schema
The schema includes specific compensation conventions (CTC in INR LPA), notice period statuses, and relocation preferences typical of tech recruitment in India:

```json
{
  "personal": {
    "legal_first_name": "Yasar",
    "legal_last_name": "A",
    "preferred_name": "Yasar",
    "email": "yasar@example.com",
    "phone": "+91-9876543210",
    "current_city": "Chennai",
    "state": "Tamil Nadu",
    "country": "India",
    "postal_code": "600001",
    "links": {
      "linkedin": "https://www.linkedin.com/in/yasar",
      "github": "https://github.com/yasar",
      "portfolio": "https://yasar.dev"
    }
  },
  "india_job_market": {
    "notice_period_days": 30,
    "notice_period_negotiable": true,
    "currently_serving_notice": false,
    "last_working_day": null,
    "current_ctc_lpa": 12.0,
    "current_fixed_ctc_lpa": 11.0,
    "current_variable_ctc_lpa": 1.0,
    "expected_ctc_lpa": 16.0,
    "preferred_locations": ["Chennai", "Bangalore", "Hyderabad", "Remote"],
    "open_to_relocation": true,
    "work_mode_preference": "Hybrid"
  },
  "work_authorization": {
    "authorized_to_work_in_india": true,
    "requires_sponsorship": false,
    "country_of_citizenship": "India"
  },
  "experience_summary": {
    "total_years_experience": 2.5,
    "primary_role": "Backend Engineer",
    "skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "Redis", "Playwright"],
    "education": [
      {
        "degree": "B.Tech Computer Science",
        "institution": "Anna University",
        "graduation_year": 2023,
        "cgpa": 8.5
      }
    ]
  },
  "user_decisions_archive": {
    "salary_default_strategy": "ask_every_time",
    "demographic_answers": {},
    "custom_qa": {
      "are you willing to work from office 3 days a week?": "Yes"
    }
  }
}
```

---

## 5. Measurable Confidence Mapping Engine

Rather than relying on vague "zero hallucination" claims, Alfred enforces a **deterministic, metric-driven mapping engine**:

```
[Form Input Label & Metadata]
         │
         ▼
[Confidence Evaluator (Exact & Semantic Similarity)]
         │
         ├─ Confidence >= 0.85 ───► Auto-mapped from profile.json
         │
         └─ Confidence < 0.85  ───► Alfred halts and asks Yasar by voice
```

### 5.1 Measurable Rules:
1. **Confidence Scoring:** Every extracted field label is scored between `0.00` and `1.00` against `profile.json` attributes using exact alias tables and semantic similarity.
2. **Threshold ($\tau = 0.85$):**
   - **High Confidence ($\ge 0.85$):** Directly mapped from profile. (Example: "Phone Number", "Mobile", "Contact #" $\rightarrow$ `personal.phone`).
   - **Low Confidence ($< 0.85$):** Field is tagged as *unresolved*. Alfred pauses automation and asks Yasar by voice:
     > *"The form asks: 'What is your experience with Kubernetes in production?' What should I enter?"*
     Yasar's spoken reply is captured, used to fill the field, and optionally archived in `custom_qa`.
3. **Pre-Submission Listing Requirement:**
   Before asking for confirmation to submit, Alfred **must display and summarize every filled value**:
   - On screen: A structured console/log table listing every form selector, field label, and populated value.
   - By voice: A crisp spoken summary highlighting key items (Company, Role, Resume selected, CTC entered, Notice period).

---

## 6. Site Classification & India Job Market Strategy

Websites are explicitly tiered based on feasibility, terms of service risk, and automation stability:

| Portal Type | Specific Platforms | Operational Mode | Technical Scope & Constraints |
| :--- | :--- | :--- | :--- |
| **Direct Candidate Forms** | **Google Forms, Company Career Pages** | **Full Form-Fill & Submit** | High success. Semantic standard HTML inputs. Commonly used by Indian startups and tech agencies. |
| **Modern Global ATS** | **Greenhouse, Lever, Ashby** | **Full Form-Fill & Submit** | Single or two-page clean flows. Direct `<input type="file">`. No forced account creation. |
| **Indian Professional Platforms** | **Naukri, Instahyre** | **Read-and-Compare ONLY** | **No form filling. No login automation.** Alfred extracts job requirements, compares with profile, and speaks a match summary. |
| **Aggregator Networks** | **LinkedIn** | **Read-and-Compare ONLY** | **No form filling. No login automation.** Avoids LinkedIn account ban risks and ToS violations. |
| **Enterprise HR Portals** | **Workday, Taleo, SuccessFactors** | **Read-and-Compare ONLY** | **No form filling. No login automation.** Avoids brittle multi-step wizards and company-specific account creation. |

---

## 7. Recorded User Decisions

The following explicit user preferences govern the automation workflow:

1. **Cover Letter Strategy:**
   - Alfred **never** submits a generic AI cover letter.
   - If a cover letter is optional, it is skipped.
   - If mandatory, Alfred drafts a 3-paragraph letter strictly using facts from `profile.json` and the job description, renders it on screen for Yasar, and asks: *"I drafted a cover letter matching your backend projects. Take a look on screen. Do you approve it?"*
2. **Salary / CTC Expectations:**
   - Alfred asks Yasar by voice **every single time** by default: *"They ask for your expected CTC. Should I put 16 Lakhs?"*
   - Alfred only stores a static default if Yasar explicitly says: *"Use this every time."*
3. **Resume Selection:**
   - When multiple resumes exist in `data/resumes/` (e.g. `Backend_Python.pdf`, `FullStack.pdf`), Alfred evaluates keyword relevance, proposes the best match, and asks: *"I propose attaching your Backend Python resume. Okay?"*
4. **EEO & Demographics Surveys:**
   - Diversity questions (Gender, Caste/Community, Disability, Veteran) are asked **once per question type** by voice. Yasar's answer (or choice to *"Decline to state"*) is recorded in `demographic_answers` and reused automatically.

---

## 8. Test Plan & Verification Strategy

### 8.1 Local Test Fixtures (CI/CD Automated Tests)
In accordance with Hard Rule 9, automated tests never interact with real job sites or external networks. A local mock HTTP server serves deterministic test fixtures:

```
tests/fixtures/ats/
├── 01_google_forms_job_app.html        <-- Google Forms structure (input divs, textareas, radios)
├── 02_greenhouse_single_page.html      <-- Standard Greenhouse layout (contact, resume file, questions)
├── 03_lever_application.html           <-- Lever application layout
├── 04_multi_step_wizard.html           <-- Multi-step stepper with Next/Back buttons
└── 05_immediate_upload_simulation.html  <-- File input with instant AJAX upload trigger
```

### 8.2 Immediate File Upload Warning & Mitigation
> [!WARNING]
> **Sites That Upload Files on Selection:**  
> Some ATS platforms (such as certain Greenhouse and Ashby integrations) trigger an immediate background AJAX file upload the moment a file path is assigned to `<input type="file">`, before the user clicks "Submit".  
> **Mitigation:** In manual testing and fill-only mode (`--fill-only`), the file attachment step must be clearly indicated, and Alfred must never attach a file unless Yasar has already approved the proposed resume.

### 8.3 Manual Real-Link Test Definition
When testing real URLs on the web:
1. **Curated Targets:** Tests are conducted **only on jobs Yasar genuinely wants to apply for**.
2. **Fill-Only Mode (`--fill-only`):** Alfred fills out all mapped fields, attaches the approved resume, prints the full verification table on screen, and leaves the page on the final review step.
3. **Human Submission:** Alfred **does not click the submit button**. Yasar reviews the populated fields on screen and **presses the submit button himself**.

---

## 9. Open-Source Browser-Agent Libraries vs. Custom Engine

| Dimension | **Browser-Use** (`browser-use`) | **Stagehand** (`browserbase/stagehand`) | **LaVague** (`lavague`) | **Alfred Custom Playwright Engine** |
| :--- | :--- | :--- | :--- | :--- |
| **Language** | Python (Native) | TypeScript first (Python wrapper) | Python (Native) | Python 3.12 (Direct `playwright`) |
| **Approach** | Autonomous vision + DOM actions | Semantic selectors (`act`, `extract`) | Large Action Model (RAG + Agent) | Local DOM tree filtering + deterministic Playwright typing |
| **Token Cost** *(Estimated)* | **High (~10k–30k tokens/run)** | **Medium (~3k–8k tokens/run)** | **High (~15k–25k tokens/run)** | **Low (<1.5k tokens/run)** *(Estimated)* |
| **Determinism** | Low (probabilistic clicking) | Moderate (selector recovery) | Low (experimental) | **High (Deterministic mapping & schema validation)** |
| **Failure Handling** | Retries autonomously | Retries with heuristics | Retries with LAM | **Halts immediately & alerts Yasar (Honest Detection Rule)** |
| **Fit for Alfred** | Poor (too heavy, uncontrollable) | Moderate | Poor | **Optimal (Minimal dependencies, full control)** |

---

## 10. Privacy & Data Minimization

To respect Hard Rule 8 and safeguard personal data:
1. **Cloud Minimization:** Raw HTML, tracking tags, and scripts are stripped locally. Only sanitized field label strings (e.g. `["Full Name", "Expected CTC", "Notice Period"]`) are evaluated by cloud models.
2. **No PII Sent to Model:** Actual values (Yasar's phone number, address, current salary) are **never sent to the cloud model** for field mapping. The model only receives the question label to map it to a canonical key (e.g. `label: "Contact No"` $\rightarrow$ `key: "phone"`). The Python engine injects the value locally.
3. **No Credential Logging:** Job URLs, argument hashes, and status codes are recorded in `command_log.jsonl`, but personal answers and resume text are strictly excluded from logs.

---

## 11. Open Questions for Yasar

Before writing code for **Phase J1**, please confirm:

1. **Phase J1 Output Format:** When Alfred summarizes a job match by voice, would you prefer:
   - A brief voice answer only (e.g., *"Swiggy Backend Engineer in Bangalore. 80% match, missing Kubernetes."*), OR
   - A brief voice answer **plus** writing a markdown breakdown to a local file (`data/job_match.md`)?
2. **Resume Location Preference:** Would you prefer storing resumes in `D:\Projects\Alfred\data\resumes\` (gitignored) or globally in your Windows home folder `C:\Users\acer\.alfred\resumes\`?
3. **Preferred Starting Adapters in J1:** Should Phase J1 parser support any standard job URL, or should we verify Greenhouse, Lever, and Google Forms first?

---

*End of Design Document. Awaiting user feedback before proceeding.*
