# Alfred — your own voice assistant

A Python voice assistant that talks like a friendly, smart friend.
It listens through your microphone, understands you, runs commands,
and talks back in a neural voice.

## Setup

```bash
pip install -r requirements.txt
```

## Run

```bash
python jarvis.py            # wake-phrase mode: say "Hey Alfred" to activate
python jarvis.py --always   # always listening (no wake phrase needed)
python jarvis.py --text     # type commands instead of speaking (good for testing)
python jarvis.py --list-mics# show microphones and their device indices
python jarvis.py --mic-meter# 10s of your room: % of frames the VAD hears as voice
python jarvis.py --models   # list the Gemini models your key can use
python jarvis.py --models test ["question"] [model ...]  # compare speed + answers
```

Wake phrase = a greeting ("hey", "hi", "okay", "ok", "yo") + your name.
Google STT often mangles names, so matching is fuzzy — "hey elfred",
"hey alferd" etc. still work. Configure via `.env` (`GREETINGS`,
`NAME_VARIANTS`, `WAKE_THRESHOLD`).

### Session lifecycle

After the wake phrase Alfred stays active for `SESSION_TIMEOUT` seconds
(default **60**). Say the wake phrase again to extend it. The rules:

- The countdown **restarts only after Alfred has finished speaking**, so a long
  reply cannot eat the window.
- A misheard utterance (`not_understood`) **never ends the session** — Alfred
  keeps listening and grants `SESSION_MISS_GRACE` (default 10s) extra.
- The session ends only on silence (`idle_timeout`), Ctrl-C (`interrupted`) or
  "goodbye" (`exit`).
- Start and end are printed and written to `command_log.jsonl` as
  `session:start:wake_phrase` / `session:end:<reason>`, so a stray
  "[Listening for wake phrase...]" banner always has a logged reason above it.

## Personality

Alfred is meant to feel like a friend, not a servant. The system prompt
(`SYSTEM_PROMPT` in `brain.py`) asks for:

- plain everyday words, no butler act, no "sir" or "madam";
- **one to three short sentences** per answer, since it is spoken aloud;
- no unprompted apologies and no repeating the question back;
- honesty about his own internals — if you ask about his software, audio or
  hardware, he says he doesn't know instead of guessing.

The offline fallback replies in `brain.py` and the canned command replies in
`jarvis.py` follow the same voice.

## Microphone

- Startup prints the selected mic name + index, the listen settings, and
  calibrates for ambient noise **once** (see below). Not on every listen.
- `--list-mics` shows all input devices (laptop mic, headset, etc.).
- Set `MIC_INDEX=<n>` in `.env` to pin a device (e.g. your Bluetooth headset).
- Say **"recalibrate"** (or "calibrate the microphone") anytime to re-run
  ambient-noise calibration — useful when switching between laptop mic
  and headset.

### Check your own noise floor

`python jarvis.py --mic-meter` (or `--mic-meter 30` for longer) measures for ten
seconds and prints, second by second, the share of 30ms frames the VAD calls
voice, then the total:

```
[mic-meter] t= 1s voiced=  0.0% (0/32 frames)
[mic-meter] t= 2s voiced= 87.5% (28/32 frames)
[mic-meter] total voiced= 43.8% (140/320 frames over 10.0s)
```

A quiet room should read near 0%; talk and watch it rise. That number is the
room as the end-of-phrase detector sees it, with no energy threshold involved,
so it says whether a bad listen was the microphone or the room.

### End of phrase: voice activity, not loudness

The old method ended a phrase when the microphone's energy stayed under a
threshold frozen at startup. In a room whose noise floor sits above that
threshold every frame reads as speech, the pause is never detected, and each
listen runs to `PHRASE_TIME_LIMIT` — 30s inside a session. `command_log.jsonl`
shows exactly that: listens that transcribed nothing, 32-34s apart.

Now `webrtcvad` classifies every 30ms frame from its spectral shape, so room
loudness no longer decides where a phrase ends: it ends 0.7s after the last
voiced frame (`VAD_HANGOVER`). `webrtcvad-wheels` has a cp312 win_amd64 wheel
(the original `webrtcvad` ships none and needs a C compiler). Silero VAD was the
other candidate; it is more accurate on very short speech but drags in a 127MB
torch wheel for one yes/no per frame. If the VAD cannot run, Alfred says so on
the `[listen]` line and uses the energy method.

### Listen tuning

Every listen prints exactly one diagnostic line — when speech started, when it
stopped, and why the listen ended:

```
[listen] pause=1.10s phrase_limit=30.0s timeout=15.0s non_speaking=0.50s dyn_energy=False energy=801 engine=webrtcvad speech=17:42:13.912->17:42:16.203 (2.29s) listen=2.98s ended=speech_pause stt=1.20s -> heard (4.2s)
```

`ended=` is why the phrase stopped: `speech_pause` (0.7s of no voiced frame),
`phrase_limit`, `stream_end`, or `energy_pause(1.10s)` when the fallback ran.
`speech=n/a` means the energy fallback was used — it cannot report its start.
The reason after the arrow is one of `heard`, `empty_transcript`,
`not_understood`, `timeout_no_speech`, `stt_error`.

Every listen also writes one record to `command_log.jsonl` — `action: "listen"`
with `engine`, `speech_s`, `listen_s`, `ended`, `stt_s` and `result`. It carries
measurements only, never what was said, so two sessions can be compared later:

```json
{"ts": "2026-11-24T17:42:16", "heard": "", "action": "listen", "engine": "webrtcvad", "speech_s": 2.291, "listen_s": 2.98, "ended": "speech_pause", "stt_s": 1.198, "result": "heard"}
```

- `PAUSE_THRESHOLD` (default **1.1s**) — how long a pause ends your utterance.
  The library default of 0.8s cut words off mid-sentence.
- `PHRASE_TIME_LIMIT` (default **6s**) and `SESSION_PHRASE_TIME_LIMIT`
  (default **30s**) — hard caps on one utterance; sessions allow longer
  questions.
- `DYNAMIC_ENERGY` (default **0** = off) — adaptive energy tracking was
  re-deriving the threshold mid-conversation (801 → 1772), leaving the mic deaf
  after a quiet reply. With it off the threshold is calibrated once and frozen.
- `ENERGY_MIN` / `ENERGY_MAX` (default 200 / 3500) — clamp applied to the
  calibrated threshold so a noisy room can't pin it out of range.
- `SESSION_LISTEN_TIMEOUT` (default **15s**) — longest single listen inside a
  session; it is also capped by the time left, so a listen never overruns the
  session deadline.
- `VAD_ENABLED` (default **1**), `VAD_HANGOVER` (default **0.7s**),
  `VAD_AGGRESSIVENESS` (default **2**) — end the phrase by voice activity.
  Keep the hangover above the longest pause inside a sentence (measured 480ms
  on synthesised speech). `VAD_ENABLED=0` restores the energy method.

## AI brain (auto-detected)

1. **Gemini** — set `GEMINI_API_KEY` (from https://aistudio.google.com).
   Fastest in testing; replies stream in token by token. Model is
   `GEMINI_MODEL` (default `gemini-3.5-flash-lite`). The key goes in an
   `x-goog-api-key` header, never the URL (Google's documented form, and its
   key best-practice page warns against query-string keys). Every error
   message, print and log line is redacted before it can carry the key.
2. **Groq** — set a free `GROQ_API_KEY` from https://console.groq.com.
3. **Ollama** — if `http://localhost:11434` is running, uses your local model
   (`ollama pull llama3.2`).
4. **Built-in** — offline fallback: witty canned responses plus all commands.

The chain is Gemini → Groq → Ollama → built-in, and it is walked on failure,
not just at startup: each configured Gemini model gets one retry after a 429 or
503 (default 1s, `GEMINI_RETRY_DELAY`), then the next model in `GEMINI_MODELS`
is tried, then Groq, then Ollama, then the built-in replies. The `[timing]`
line and every `command_log.jsonl` brain entry say which model answered and
how many retries it took. A stream that dies halfway is **not** restarted on
another model — that would splice two answers together; it just stops.

### Choosing a Gemini model

Which models your key can actually use is asked from the API, never guessed:

```bash
python jarvis.py --models          # every text model this key can call
```

To compare speed and answer quality, ask the same question of several models
(the same prompt each time, timed like a voice turn — time to first token and
total):

```bash
python jarvis.py --models test "What is an API? Two short sentences."
python jarvis.py --models test "What is an API?" gemini-3.5-flash-lite gemini-3.6-flash
```

With no model names it tests the flash family plus the one in `GEMINI_MODEL`.
Each row prints as soon as it finishes, then a fastest-first summary; failures
(503, timeout, quota) are reported per model and the API key is always
redacted. Set `GEMINI_MODEL` in `.env` to whichever you preferred.

`--compare` is the proper comparison: four prompts that matter for a voice
assistant (reasoning, a factual lookup, a long "explain like a friend" answer,
and a question in Tamil), three runs each, at temperature 0, with the voice
system prompt off and room for a long answer:

```bash
python jarvis.py --compare                      # the four default models
python jarvis.py --compare gemini-3.5-flash-lite gemini-3.8-flash runs=5
```

It prints the median time to first token and total per prompt and per model,
the actual answers, and how many chunks each answer arrived in — so whether a
long answer streams or lands in one piece is measured, not assumed. Models the
listing offers but the API refuses (404, 429, 503) are reported as failed.

Function calling (clock, disk space, biggest folders) is **designed, not
implemented**: `docs/gemini-tools-design.md` has the tool list, the path
allowlist and the confirmation rules, and is waiting for approval.

### Timing

Every spoken AI answer ends with one timing line, so lag can be attributed
instead of guessed at:

```
[timing] stt=0.42s first_token=0.95s first_audio=2.10s total=6.31s backend=Gemini (gemini-3.5-flash-lite)
```

- `stt` — transcription time (`recognize_google`), also shown in the
  `[listen]` line as `stt=`.
- `first_token` — from the start of the turn to the first streamed token.
- `first_audio` — from the start of the turn to the first sentence playing.
- `total` — the whole turn, including the last sentence finishing.
- `backend` — the brain that answered.

`n/a` means that stage never happened (nothing was heard, or the answer was
empty). Speech is pipelined: the next sentence is synthesized while the
current one plays, so `first_audio` no longer waits for the whole reply.

## Voice

Default TTS is **edge-tts** neural voice (`en-GB-RyanNeural`). Change via `.env`:

```
JARVIS_VOICE=en-US-GuyNeural
JARVIS_RATE=+10%
JARVIS_PITCH=+5Hz
```

Falls back to Windows SAPI voices if edge-tts synthesis fails for that
sentence. Synthesis and playback are separate stages, so the next sentence's
audio is generated while the current one is being spoken.

## Commands

| Say | Does |
|---|---|
| "what time is it" / "what's the date" | Tells time/date |
| "open notepad / calculator / paint / explorer" | Opens apps |
| "open the website github" / "go to youtube.com" / "open youtube" | Opens websites |
| "search google for \<query\>" / "google \<query\>" / "search for \<query\>" | Google search |
| "play \<song\> on youtube" | YouTube search |
| "tell me a joke" | Random joke |
| "remember that \<fact\>" | Saves to `memory.json` |
| "what do you remember" | Recalls saved facts |
| "battery" | Shows battery % (laptops) |
| "recalibrate" | Re-runs mic noise calibration |
| "speak tamil" / "speak english" | Switches STT language and voice |
| "goodbye" | Shuts Alfred down |

Destructive commands (shutdown / restart / lock) are **disabled** — Alfred
refuses them on voice. Anything unrecognized goes to the AI brain.

### Web actions are explicit only

Opening a browser tab is always an explicit request. A question that merely
mentions Google or searching — "what is google", "how did you open the google
chrome", "tell me about my research" — is answered by the AI brain and never
touches the browser.

The patterns are anchored at the start of the utterance and require an
internet verb plus a target:

- search / google / "look X up on google" as the leading verb
- `open` / `go to` / `visit` + a real domain (`youtube.com`), or an explicit
  "open the website X"
- "open X" with a single site name (`open youtube` → `youtube.com`)
- "play X on youtube"

Each web action prints the rule that fired and the URL:

```
[web] rule=web_search url=https://www.google.com/search?q=thinkpads
```

and the `command_log.jsonl` line for that utterance carries the same
`rule` and `url` fields, so a surprise tab can always be traced to the
pattern that opened it:

```json
{"ts": "...", "heard": "search google for thinkpads", "action": "command", "rule": "web_search", "url": "https://www.google.com/search?q=thinkpads"}
```

## Files

- `jarvis.py` — listening loop, commands, session management
- `wake.py` — fuzzy wake-phrase detection (greeting + name variant)
- `wakeword.py` — optional Porcupine/openWakeWord engine interface
- `brain.py` — AI backend (Ollama → Groq → built-in) + conversation history
- `tts.py` — neural voice (edge-tts) with SAPI fallback
- `config.py` — single source of truth (name, wake words, mic, voice)
- `memory.json` — runtime fact store (gitignored)
- `command_log.jsonl` — every utterance + action taken (gitignored, ~1MB cap)
- `tests/` — pytest suite (command matcher, confirmation gate, wake phrases)
