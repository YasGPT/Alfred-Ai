# Alfred: a personal voice assistant, inspired by Iron Man's Jarvis

## Vision
Alfred is a personal assistant for one user (Yasar). He talks and Alfred answers, like a smart, friendly person who is always available. The user wants to stop opening ChatGPT or Claude for every question: he asks by voice, in English or Tamil, and gets short, accurate answers. Later Alfred should also control the user's own laptop by voice, with safe confirmations.
Jarvis is the inspiration, not a literal spec. Realistic and safe beats flashy.

## Final target (three parts)
1. Android app (voice-first): wake phrase "Hey Alfred", speech in, speech out. Android only; no iOS.
2. Backend (Python, FastAPI): holds the keys, the brain (LLM cascade), conversation history and tool routing.
3. Laptop agent: runs a fixed, allowlisted set of tools on the user's Windows laptop (system info, folder sizes, open/close apps, volume, Chrome tabs through an extension).
Flow: phone -> backend -> laptop agent. The laptop agent connects outward or over a private tunnel; no open ports to the internet.

## Current state (desktop prototype, Windows, Python 3.12)
- Voice loop: wake phrase with fuzzy matching (wake.py), session window, webrtcvad end-of-speech detection (vad.py), Google STT (English and Tamil), edge-tts neural voices with sentence-by-sentence streaming and SAPI fallback.
- Brain (brain.py): Gemini API first, then Groq, then Ollama, then canned replies. Header-based API key, retry on 429/503, per-turn [timing] line.
- Commands: a regex fast path for plain things (time, date, open simple apps) runs before the AI.
- Safety: shutdown/restart/lock are disabled; a confirmation gate exists; every utterance and tool call goes to command_log.jsonl without secrets.
- Tools: read-only tool calling being built (tools/ package). Status is in git log and docs/gemini-tools-design.md; update this brief when it changes.
- Project folder: D:\Projects\Alfred. Branches per task. Tests: pytest, all system calls mocked.

## Principles
1. Safety first. The model never gets a shell. Tools are a fixed list with risk tiers (READ, REVERSIBLE, DESTRUCTIVE). Destructive actions are not implemented unless the user explicitly approves a design.
2. Confirmation is bound to the exact action and arguments, needs an explicit "yes", and expires after 15 seconds.
3. Privacy: tool results go to a cloud model, so return the minimum (names and sizes, never file contents; tab titles and domains, never full URLs).
4. Free-first: Gemini, Groq and Ollama sit behind one brain interface so a provider can be swapped by config.
5. Voice-friendly output: short plain sentences, no markdown, no lists, a friendly tone (no butler act).
6. Honesty: never claim something is tested without real output; say what you could not test (microphone, speakers, network).
7. Clean, readable code with small functions and short comments explaining WHY, because the owner is learning backend development and reads every diff.

## Lessons from real bugs (do not repeat)
- A test ran a real "shutdown" and powered off the user's PC. Tests must never execute real system actions.
- Plain substring rules ("google", "search") opened Chrome tabs during normal talk. Anchor patterns and log which rule fired.
- An error message printed the API key. Keep keys in .env only, send them in headers, redact everywhere, never read or print .env.
- The session timer expired while Alfred was speaking. Timers start after speech ends.
- A frozen energy threshold made listening run to the 30 s cap. Use VAD, not loudness.
- A stream parser read only the first part of each chunk and cut answers mid-sentence.

## Non-goals (for now)
iOS, public release, multi-user accounts, a "run any command" tool, deleting files, shutdown/restart, anything that needs paid services.

## Roadmap
1. Read-only tools (current). 2. Reversible app/system control and Chrome tabs via extension. 3. FastAPI backend. 4. Android app (push-to-talk first, wake word later). 5. Phone-to-laptop control. 6. File deletion design, only after separate approval.

## Working rules
One logical change per commit with tests; report the test count; stop after each phase for the user's live test; one agent writes at a time per folder; never push; never touch .env.
