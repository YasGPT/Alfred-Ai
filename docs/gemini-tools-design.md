# Gemini function calling for Alfred — design & specification

Status: **Approved for Phase 1.** Phase 1 read-only tools are implemented. Mutating and browser tools await Phase 2 and Phase 3.

Goal: Let Alfred answer spoken questions reaching facts that only this computer knows — the clock, disk space, folder sizes, system status (battery, CPU, RAM), and running apps — safely, with strict read-only guarantees, zero shell access, and privacy-preserving audit logs.

Everything below adheres to the Hard Rules:
1. The model never gets a shell. No eval, no PowerShell/cmd strings.
2. Every tool is a registered function with: name, description, JSON schema, risk tier (`READ` / `REVERSIBLE` / `DESTRUCTIVE`), timeout, and result-size cap. Dispatcher validates arguments against the schema, rejecting unknown tools and extra arguments.
3. `DESTRUCTIVE` tools are strictly rejected in the dispatcher.
4. Confirmation engine: pending action stores exact tool name and SHA-256 hash of exact arguments. Next utterance must be an explicit "yes" within 15 seconds. Anything else cancels.
5. Kill switch: "stop", "cancel", "never mind" clears pending actions and stops speech. Environment flags: `TOOLS_ENABLED` (default 1) and `CONTROL_MODE` (`readonly` | `standard`, default `readonly`).
6. Audit log: one line per tool call in `command_log.jsonl` (`tool`, `arg_hash`, `status`, `duration_ms`). Never log raw file contents, personal data, or API keys.
7. Limits per turn: at most 4 tool calls and a 12-second deadline.
8. Privacy: tool results return minimum facts (names, sizes, counts), never file contents. Allowed roots: `C:\Users\acer` and `D:\`. The project folder lives inside `D:\`, so no tool may ever read file contents there.

---

## 1. How a function-calling turn runs

```
utterance ──► handle_command()  (fast path: time/date/memory/built-in)
                │ no match
                ▼
      brain.ask_stream(prompt, history, tools=...)
                │ POST streamGenerateContent {contents, tools}
                ▼
   chunk has parts[0].functionCall? ──no──► yield text (today's path)
                │ yes
                ▼
   tools.execute_tool(name, args)  ← local, allowlisted, read-only
                │
                ▼
   POST again {contents + functionCall + functionResponse}  (round 2)
                │
                ▼
            text answer ──► TTS (streamed sentence-by-sentence)
```

Rules for the loop:
- **Max 2 rounds** (one tool round + one answer). A third `functionCall` is rejected with a spoken apology.
- **Whole-turn deadline 12 s.** Anything over that aborts tool execution and returns what was generated or a clean timeout notice.
- **Max 4 tool calls per turn.**
- **Tool calls are never streamed to TTS.** Only final text is spoken.
- **Unknown tool name or extra arguments = refusal.**
- **Privacy**: The model never sees file contents, only folder names, counts, and sizes.
- **Audit log**: Every tool call is logged to `command_log.jsonl` as:
  `{"action": "tool", "tool": "...", "arg_hash": "...", "status": "ok"|"error", "duration_ms": ...}`.

---

## 2. Tool list (Phase 1: READ-ONLY tier)

All tools in Phase 1 have `risk_tier = READ`. They execute without user confirmation because they do not mutate state.

### 2.1 `get_current_datetime`
- **Description**: Current local date, time, weekday, and timezone on this computer.
- **Parameters**: `timezone` (optional string, e.g. "Asia/Kolkata").
- **Output**: `{"local": "...", "weekday": "Tuesday", "timezone": "...", "utc_offset": "+05:30"}`.

### 2.2 `get_disk_space`
- **Description**: Free and total space on the drive holding a path.
- **Parameters**: `path` (optional string, defaults to user home folder `C:\Users\acer`).
- **Output**: `{"path": "C:\\Users\\acer", "drive": "C:", "total_gb": 476.9, "free_gb": 88.4, "used_percent": 81.5}`.

### 2.3 `get_folder_size`
- **Description**: Total size and file count of a folder inside allowed roots.
- **Parameters**: `path` (required string).
- **Caps**: Max 20,000 files, 5.0 s timeout. Returns `truncated: true` if capped.
- **Output**: `{"path": "...", "size_gb": 12.4, "size_mb": 12697.6, "files": 18342, "truncated": false, "seconds": 0.8}`.

### 2.4 `get_biggest_folders`
- **Description**: Largest subfolders directly inside a folder, sorted descending.
- **Parameters**: `path` (required string), `top_n` (integer 1-10, default 5), `depth` (integer 1-3, default 2).
- **Caps**: Max 20,000 files total, 5.0 s timeout. Returns `truncated: true` if capped.
- **Output**: `{"path": "...", "folders": [{"name": "Downloads", "size_gb": 41.2, "size_mb": ..., "files": 1204}], "scanned_files": 21933, "truncated": true, "seconds": 3.1}`.

### 2.5 `get_system_status`
- **Description**: System health including battery percentage and charging state, CPU usage, and RAM usage.
- **Parameters**: None.
- **Implementation**: Pure Python `psutil` (no PowerShell, no shell subprocess).
- **Output**: `{"battery": {"percent": 91, "plugged": true}, "cpu_percent": 8.3, "ram": {"total_gb": 15.8, "used_gb": 12.4, "percent": 78.8}}`.

### 2.6 `list_running_apps`
- **Description**: Names and memory usage of running user applications.
- **Parameters**: `limit` (integer 1-20, default 15).
- **Privacy & Safety**: Returns process name and RSS memory in MB only. Never returns command line arguments, window contents, or user file paths.
- **Output**: `{"apps": [{"name": "chrome.exe", "memory_mb": 450.2}, ...], "count": ...}`.

---

## 3. Allowed Roots & Path Validation

1. **Allowed roots**: `C:\Users\acer` and `D:\`.
2. **Canonicalization**: All paths pass through `os.path.realpath(os.path.abspath(path))`.
3. **Denial rules**:
   - Paths outside allowed roots (or escaping via `..`).
   - UNC/network shares (`\\...`).
   - Windows system directories: `C:\Windows`, `C:\Program Files`, `C:\Program Files (x86)`.
   - Sensitive folders: `$Recycle.Bin`, `System Volume Information`, `AppData`.
   - Symlinks or junctions resolving outside allowed roots.
4. **Never read file contents**: The tools exclusively inspect directories, names, and sizes. No tool opens any file for reading or writing.

---

## 4. Confirmation Engine (for future REVERSIBLE tools)

1. Stored in memory as:
   `{"tool": tool_name, "arg_hash": sha256_hex, "description": "...", "expires": timestamp, "wake_heard": bool}`.
2. Window: exactly 15 seconds (`TOOL_CONFIRM_TIMEOUT = 15.0`).
3. Confirmation utterance: strictly explicit "yes" (`yes`, `yeah`, `do it`, `confirm`).
4. Any other utterance or "stop" / "cancel" / "never mind" cancels immediately.
5. `DESTRUCTIVE` tools are rejected outright by policy; they cannot be confirmed.

