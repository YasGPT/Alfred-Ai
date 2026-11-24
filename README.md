# Alfred — your own British butler AI assistant

A Python voice assistant with a polite, dry-witted butler persona.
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
```

Wake phrase = a greeting ("hey", "hi", "okay", "ok", "yo") + your name.
Google STT often mangles names, so matching is fuzzy — "hey elfred",
"hey alferd" etc. still work. Configure via `.env` (`GREETINGS`,
`NAME_VARIANTS`, `WAKE_THRESHOLD`). After the wake phrase, Alfred stays
active for ~30 seconds — say the wake phrase again to extend the session.

## Microphone

- Startup prints the selected mic name + index and calibrates for ambient noise.
- `--list-mics` shows all input devices (laptop mic, headset, etc.).
- Set `MIC_INDEX=<n>` in `.env` to pin a device (e.g. your Bluetooth headset).
- Say **"recalibrate"** (or "calibrate the microphone") anytime to re-run
  ambient-noise calibration — useful when switching between laptop mic
  and headset.

## AI brain (auto-detected)

1. **Ollama** — if `http://localhost:11434` is running, uses your local model
   for real conversations (`ollama pull llama3.2`).
2. **Groq** — copy `.env.example` to `.env`, add a free `GROQ_API_KEY`
   from https://console.groq.com.
3. **Built-in** — offline fallback: witty canned responses plus all commands.

## Voice

Default TTS is **edge-tts** neural voice (`en-GB-RyanNeural`). Change via `.env`:

```
JARVIS_VOICE=en-US-GuyNeural
JARVIS_RATE=+10%
JARVIS_PITCH=+5Hz
```

Falls back to Windows SAPI voices if edge-tts fails.

## Commands

| Say | Does |
|---|---|
| "what time is it" / "what's the date" | Tells time/date |
| "open notepad / calculator / paint / explorer" | Opens apps |
| "open the website github" / "go to youtube" | Opens websites |
| "search for \<query\>" / "google \<query\>" | Google search |
| "play \<song\> on youtube" | YouTube search |
| "tell me a joke" | Random joke |
| "remember that \<fact\>" | Saves to `memory.json` |
| "what do you remember" | Recalls saved facts |
| "battery" | Shows battery % (laptops) |
| "recalibrate" | Re-runs mic noise calibration |
| "goodbye" | Shuts Alfred down |

Destructive commands (shutdown / restart / lock) are **disabled** — Alfred
refuses them on voice. Anything unrecognized goes to the AI brain.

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
