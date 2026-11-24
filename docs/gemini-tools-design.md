# Gemini function calling for Alfred — design (no code yet)

Status: **proposal, awaiting approval.** Nothing in this document is implemented.

Goal: let a spoken question reach facts that only this computer knows — the
clock, how full a disk is, which folders are eating space — without Alfred
guessing, and without giving the model any way to touch the filesystem.

Everything below assumes the current shape of the app: `brain.ask_stream()`
yields text for `jarvis.speak_brain_answer()`, and the web/command rules in
`jarvis.handle_command()` get first refusal on an utterance.

---

## 1. How a function-calling turn would run

```
utterance ──► handle_command()  (existing fast path: time/date/web/open)
                │ no match
                ▼
      brain.ask_stream(prompt, history, tools=...)
                │ POST streamGenerateContent {contents, tools}
                ▼
   chunk has parts[0].functionCall? ──no──► yield text (today's path)
                │ yes
                ▼
   tools.execute(name, args)  ← local, allowlisted, read-only
                │
                ▼
   POST again {contents + functionResponse}  (round 2)
                │
                ▼
            text answer ──► TTS (unchanged)
```

Rules for the loop:

- **Max 2 rounds** (one tool round + one answer). A third `functionCall` is
  answered with a hard error and the turn ends with a spoken apology.
- **Whole-turn deadline 12 s.** Anything over that returns what has been
  spoken/streamed plus "that took too long, ask me again".
- **Tool calls are never streamed to TTS.** Only final text is spoken, so a
  function call cannot be read aloud by accident.
- **Unknown tool name = refusal.** The model may not invent a tool; the
  executor only knows the declarations in §2 and rejects anything else with
  `{"error": "unknown tool"}`.
- **The model never sees a path it did not ask for**, and never sees the
  contents of a file: only sizes and counts.
- Every call is logged to `command_log.jsonl` as
  `{"action": "tool", "tool": ..., "args": ..., "ms": ..., "ok": ...}`.
- If the tool round fails (bad args, denied path, timeout), Alfred says one
  short sentence and answers from the model without the tool result. It does
  not silently retry the same call.

### Why bother, when "what time is it" is already a regex

`jarvis.handle_command()` already answers time/date instantly. That stays: it
is faster and works offline. Function calling earns its place for *compound*
or *vague* questions the regex cannot catch — "is my disk nearly full, and
what's the date on Friday", "which folder is eating my space" — and for Tamil
phrasing of the same questions. The fast path runs first, so adding tools
never slows down the questions that already worked.

---

## 2. Tool list (read-only, v1)

All four are pure: same input → same output, no writes, no shell, no network.

### 2.1 `get_current_datetime`

```json
{
  "name": "get_current_datetime",
  "description": "The computer's current local date, time, weekday and time zone. Use for any question about now, today, tomorrow's date, or the day of the week.",
  "parameters": {
    "type": "OBJECT",
    "properties": {
      "timezone": {
        "type": "STRING",
        "description": "Optional IANA zone such as Asia/Kolkata. Omit for this computer's zone."
      }
    }
  }
}
```

Returns:

```json
{"local": "2026-11-24T18:32:05+05:30", "weekday": "Tuesday",
 "timezone": "Asia/Kolkata", "utc_offset": "+05:30"}
```

`timezone` is resolved with `zoneinfo` and **only from a fixed set** of zones
(the user's own plus a handful of common ones); an unknown zone is an error,
not a silent fallback. No arguments = local time, no I/O.

### 2.2 `get_disk_space`

```json
{
  "name": "get_disk_space",
  "description": "Free and total space on the drive that holds a folder. Use when asked how full the disk is or whether there is room for something.",
  "parameters": {
    "type": "OBJECT",
    "properties": {
      "path": {"type": "STRING", "description": "A folder path. Defaults to the user's home folder."}
    }
  }
}
```

Returns:

```json
{"path": "C:\\Users\\acer", "drive": "C:", "total_gb": 476.9,
 "free_gb": 88.4, "used_percent": 81.5}
```

Uses `shutil.disk_usage()` — volume figures, explicitly *not* "size of this
folder" (a common model mistake; the description says so).

### 2.3 `get_folder_size`

```json
{
  "name": "get_folder_size",
  "description": "Total size and file count of one folder, measured by walking it. Slow on very large folders; capped.",
  "parameters": {
    "type": "OBJECT",
    "properties": {
      "path": {"type": "STRING", "description": "Folder inside an allowed root."}
    },
    "required": ["path"]
  }
}
```

Returns:

```json
{"path": "...", "size_gb": 12.4, "files": 18342, "truncated": false,
 "seconds": 0.8}
```

### 2.4 `get_biggest_folders`

```json
{
  "name": "get_biggest_folders",
  "description": "The largest sub-folders directly inside a folder, biggest first. Use for 'what is eating my disk space'.",
  "parameters": {
    "type": "OBJECT",
    "properties": {
      "path": {"type": "STRING", "description": "Folder inside an allowed root."},
      "top_n": {"type": "INTEGER", "description": "How many folders to list, 1-10. Default 5."},
      "depth": {"type": "INTEGER", "description": "How deep to look, 1-2. Default 1."}
    },
    "required": ["path"]
  }
}
```

Returns:

```json
{"path": "...", "folders": [{"name": "Downloads", "size_gb": 41.2,
 "files": 1204}], "scanned_files": 21933, "truncated": true, "seconds": 3.1}
```

### 2.5 Shared budget for the size tools

| Limit | Value | Why |
| --- | --- | --- |
| Files walked per call | 20 000 | keeps a spoken turn under the 12 s deadline |
| Wall clock per call | 5 s | hard stop; returns `truncated: true` |
| Depth | 1 or 2, never recursive-forever | avoids the whole drive |
| Result rows | 10 | anything longer is unusable when spoken |

When truncated, the tool says so, and Alfred says "that's a partial figure".

---

## 3. Allowlist rules

Paths reach Alfred through speech-to-text, so they are *untrusted input* and
also often wrong. The rules are therefore deny-by-default.

1. **Explicit roots only.** `TOOL_ROOTS` in `.env` (comma separated). Nothing
   is allowed unless it is under one of them. Empty/unset = the tools refuse
   everything and Alfred says tools are not configured.
2. **Suggested default** (if the user wants one):
   `%USERPROFILE%\Desktop`, `%USERPROFILE%\Documents`, `%USERPROFILE%\Downloads`,
   plus the folder Alfred lives in. Not the whole drive, not `C:\Windows`.
3. **Canonicalise before comparing.** `os.path.realpath()` then compare
   case-insensitively with `os.path.normcase`, and require a separator after
   the root (`C:\Users\acer\DocumentsX` must not match
   `C:\Users\acer\Documents`).
4. **Reject** (with a spoken reason, not a stack trace):
   - paths outside every root, including `..` escapes;
   - UNC and network paths (`\\server\share`);
   - drives not in `TOOL_ROOTS`;
   - anything that resolves through a symlink or junction to outside a root;
   - `C:\Windows`, `C:\Program Files*`, `%APPDATA%`, recycle bins — even if a
     root would technically contain them;
   - file paths where a folder is required (a file is an error, not "its
     parent folder").
5. **Relative paths** resolve against the user's home folder, then go through
   the same checks.
6. **No new syntax.** The tools take a path string, never a glob, wildcard,
   shell fragment or `~` expansion from the model. Alfred expands `~` itself
   only for the user's own utterance.
7. **Read-only, full stop.** v1 opens nothing for writing, never creates,
   moves, deletes, renames or changes permissions, and never `subprocess`.
8. **Output is data, not instructions.** Folder names are quoted back as
   names; Alfred never treats a file name as something to do.
9. **Log the decision**: every request logs the canonical path and
   allow/deny, so a refused "Documents" can be debugged later.

---

## 4. Confirmation rules for future tools that change things

Nothing mutating ships in v1. When it does (files, apps, settings), it runs
under these rules — they are part of the design so the read-only tools do not
accidentally establish a habit of auto-execution.

1. **Two classes, declared per tool**: `read_only` (may run silently) and
   `mutating` (never runs without confirmation). The class is set in code,
   never by the model or the prompt.
2. **Plan first, in one spoken sentence**, with the concrete target:
   "Delete 3 files in Downloads, about 41 MB. Say yes to confirm." Not
   "shall I proceed?".
3. **Confirmation is the user's, not the model's.** Alfred waits for the next
   utterance (≤ 15 s) and accepts only an explicit yes (`yes`, `yeah`, `do it`,
   `confirm`, `சரி`). Anything else — silence, a new question, "hmm" — cancels.
4. **Bound to the exact action.** The confirmation carries a hash of
   (tool, canonical arguments). Any change to the arguments after the "yes"
   voids it; the model cannot widen "these 3 files" to a folder.
5. **One action per confirmation.** No batching, no "and also", no reuse of a
   "yes" for a second call, no remembered permission across sessions.
6. **No silent repeats.** A retry after failure needs a fresh confirmation
   showing the new state.
7. **Irreversible or system-level actions are excluded, not confirmed**:
   `shutdown`, `restart`, `format`, disk wipe, deleting outside an allowlisted
   root, anything touching `System32`, startup entries or the registry. They
   are not tools at all; if asked, Alfred says he can't do that.
8. **Dry run by default for anything bulk** (more than 5 items or >100 MB):
   the plan lists counts and totals, and a second "yes" only after the dry run.
9. **Tests never execute mutations for real.** Every mutating tool has a
   mock that records the call; the earlier standing rule (never really
   shutdown/restart/lock in a test) extends to delete/move.
10. **Log both sides**: the plan, the confirmation (or the cancel), the
    arguments and the result, in `command_log.jsonl`.
11. **Voice-specific failure mode**: STT can turn "no" into "now". A mutating
    confirmation must be a short standalone utterance, and if the transcript
    is anything other than an exact yes it is treated as no.

---

## 5. What changes in the code (when approved)

- `tools.py` (new): declarations, `execute(name, args)`, allowlist checks,
  the walkers, the caps. No network, no writes, no `subprocess`.
- `brain.py`: optional `tools=` on `_chat_gemini_stream`, parse
  `functionCall` parts, one extra round, and `TOOLS_WANTED` so the API is
  only asked for tools when they are configured.
- `jarvis.py`: pass the tool set on brain turns, speak one sentence on a
  refused/truncated tool, and log the tool rows in `command_log.jsonl`.
- `config.py`: `TOOL_ROOTS`, limits (files, seconds, rows).
- `.env.example` + README: the allowlist and what each tool reports.
- Tests: allowlist escapes (unit), argument validation, caps/truncation,
  two-round loop against a fake stream, "unknown tool" refusal, no TTS of a
  functionCall part, and an end-to-end text-mode turn with a faked model.

## 6. Decisions I need from you

1. **Roots**: is the suggested Desktop/Documents/Downloads + app folder right,
   or do you want a specific folder list?
2. **"Biggest folders" scope**: top-level only (fast, one level) or also
   second level (slower, more useful for "where did my space go")?
3. **Latency vs. coverage**: keep the instant regex answer for time/date
   (default), or always route date/time questions through the model so
   compound questions work?
4. **Mutating tools later**: out of scope for now — confirm that this is the
   right line, and whether any future write needs the stricter spoken-phrase
   confirmation (rule 7) rather than a simple yes.
