# JARVIS — your own AI assistant

A Python voice assistant inspired by Tony Stark's JARVIS. It listens through your
microphone, understands you, runs commands, and talks back.

## Setup

```bash
pip install -r requirements.txt
```

## Run

```bash
python jarvis.py            # wake-word mode: say "Jarvis" or "Friday" to activate
python jarvis.py --always   # always listening (no wake word)
python jarvis.py --text     # type commands instead of speaking (good for testing)
```

After the wake word, JARVIS stays active for ~30 seconds — chain commands
("Jarvis, what's the time? ... Jarvis, search for python tutorials").

## AI brain (auto-detected)

1. **Ollama** — if `http://localhost:11434` is running, it uses your local model
   for real conversations. Install: `winget install Ollama.Ollama`, then
   `ollama serve` + `ollama pull llama3.2`.
2. **Groq** — copy `.env.example` to `.env` and add a free `GROQ_API_KEY`
   from https://console.groq.com for fast cloud AI.
3. **Built-in** — offline fallback: witty canned responses plus all commands.

## Voice

Default TTS is **edge-tts** neural voice (`en-GB-RyanNeural`, British — closest
free option to JARVIS). Change it via env vars or `.env`:

```
JARVIS_VOICE=en-US-GuyNeural     # other neural voices work too
JARVIS_RATE=+10%                 # speak faster/slower
JARVIS_PITCH=+5Hz
```

If edge-tts fails (offline/rate-limited), it falls back to Windows SAPI voices.

## Commands

| Say | Does |
|---|---|
| "what time is it" / "what's the date" | Tells time/date |
| "open notepad / calculator / paint / explorer" | Opens apps |
| "open the website github" / "go to youtube" | Opens websites |
| "search for <query>" / "google <query>" | Google search |
| "play <song> on youtube" | YouTube search |
| "tell me a joke" | Random joke |
| "remember that <fact>" | Saves to `memory.json` |
| "what do you remember" | Recalls saved facts |
| "battery" | Shows battery % (laptops) |
| "lock the computer" / "shutdown" | System control |
| "goodbye" | Shuts JARVIS down |

Anything else goes to the AI brain, which replies in character.

## Files

- `jarvis.py` — listening loop, commands, TTS
- `brain.py` — AI backend (Ollama → Groq → built-in)
- `memory.json` — created at runtime for remembered facts
