"""Brandon — Tony Stark style voice assistant for Windows.

Usage:
    python jarvis.py            # wake-word mode ("Brandon"/"Bradd" to activate)
    python jarvis.py --always   # always listening, no wake word needed
    python jarvis.py --text     # type commands instead of speaking
"""

import json
import os
import re
import subprocess
import sys
import time
import webbrowser
from collections import deque
from datetime import datetime

import requests
import speech_recognition as sr

import brain
import config
import tts
import wakeword

NAME = config.ASSISTANT_NAME
WAKE_WORDS = config.ALL_WAKE_WORDS
MEMORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory.json")
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "command_log.jsonl")

# Destructive voice commands (shutdown/restart/lock) are DISABLED.
# Flip to True only after the confirmation gate below is battle-tested.
_DESTRUCTIVE_ENABLED = False

# Last 16 messages = 8 user/assistant turns of conversation history.
HISTORY = deque(maxlen=16)

# Pending destructive action awaiting confirmation.
# Rules: 10-second window, and the request must have come after a wake word.
PENDING = {"action": None, "expires": 0.0, "wake_heard": False}
CONFIRM_WORDS = ("confirm", "yes", "do it", "proceed", "go ahead", "affirmative")
CANCEL_WORDS = ("cancel", "no", "abort", "never mind", "stop", "negative")


LOG_MAX_BYTES = 1024 * 1024  # rotate at ~1 MB, keep newest half


def _log(heard: str, action: str) -> None:
    """Append a JSON line: timestamp, heard text, matched action."""
    try:
        import json as _json
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > LOG_MAX_BYTES:
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                lines = f.readlines()
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.writelines(lines[len(lines) // 2:])
        entry = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "heard": heard,
            "action": action,
        }
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(_json.dumps(entry) + "\n")
    except Exception:
        pass


def speak(text: str) -> None:
    """Speak text aloud (neural voice w/ SAPI fallback), also print it."""
    if text == "__EXIT__":
        return
    tts.speak(text)


def _remember_turn(user_text: str, reply: str) -> None:
    HISTORY.append({"role": "user", "content": user_text})
    HISTORY.append({"role": "assistant", "content": reply})


def listen(recognizer: sr.Recognizer, source: sr.Microphone, always_on: bool) -> str | None:
    """Listen once. Returns transcript (lowercased) or None."""
    try:
        with source:
            if not always_on:
                print("\n[Listening for wake word...]")
            recognizer.adjust_for_ambient_noise(source, duration=0.5)
            audio = recognizer.listen(source, timeout=8, phrase_time_limit=6)
        text = recognizer.recognize_google(audio).lower().strip()
    except sr.WaitTimeoutError:
        return None
    except sr.UnknownValueError:
        return None
    except sr.RequestError as e:
        speak("My speech systems are having trouble reaching the network, sir.")
        return None
    print(f"YOU: {text}")
    return text


def _wake_pattern() -> re.Pattern:
    words = "|".join(re.escape(w) for w in WAKE_WORDS)
    return re.compile(rf"^(hey |ok |okay )?({words})\b[,.! ]*", re.IGNORECASE)


def _strip_wake(text: str) -> str:
    return _wake_pattern().sub("", text).strip()


def _contains_wake(text: str) -> bool:
    return any(w in text for w in WAKE_WORDS)


def _request_confirm(action: str, description: str, wake_heard: bool) -> str:
    """Arm a destructive action. Refuses unless wake word was heard first."""
    if not wake_heard:
        return "That command requires the wake word first, sir. I don't take destructive orders without it."
    PENDING.update(action=action, expires=time.time() + 10, wake_heard=True)
    return f"Sir, this will {description}. Say 'confirm' within ten seconds, or 'cancel'."


def _run_confirmed(action: str) -> str:
    PENDING.update(action=None, expires=0.0)
    if action == "shutdown":
        subprocess.Popen("shutdown /s /t 60", shell=True)
        return "Initiating shutdown in sixty seconds. Say 'abort shutdown' to cancel."
    if action == "restart":
        subprocess.Popen("shutdown /r /t 60", shell=True)
        return "Initiating restart in sixty seconds."
    if action == "lock":
        subprocess.Popen("rundll32.exe user32.dll,LockWorkStation", shell=True)
        return "Locking your workstation now."
    return "Nothing to confirm, sir."


def handle_command(text: str, wake_heard: bool = False) -> str | None:
    """Execute built-in commands. Returns a spoken reply, or None to fall through to AI.

    wake_heard: True only when the utterance arrived inside a wake-word session.
    """
    p = text.strip().lower()

    # --- confirmation gate for destructive commands ---
    if PENDING["action"]:
        if time.time() > PENDING["expires"]:
            PENDING.update(action=None, expires=0.0, wake_heard=False)
        elif not PENDING["wake_heard"]:
            PENDING.update(action=None, expires=0.0, wake_heard=False)
            return "Confirmation ignored — no wake word was heard for that request, sir."
        elif any(w in p for w in CANCEL_WORDS):
            PENDING.update(action=None, expires=0.0, wake_heard=False)
            return "Cancelled, sir. Standing down."
        elif any(w in p for w in CONFIRM_WORDS):
            return _run_confirmed(PENDING["action"])
        else:
            return "Pending confirmation, sir — say 'confirm' or 'cancel'."

    # Strip a leading wake word so "brandon, what's the time" still hits commands.
    p = _strip_wake(p)
    if not p:
        return "Yes, sir?"

    if re.search(r"\b(what|current) time\b|\btime is it\b", p):
        t = datetime.now().strftime("%I:%M %p").lstrip("0")
        return f"The time is {t}."

    if re.search(r"\b(what|current) date\b|\bwhat day is\b", p):
        return f"Today is {datetime.now().strftime('%A, %B %d')}."

    if re.search(r"open (notepad|calculator|paint|explorer|file explorer|cmd|terminal)", p):
        apps = {
            "notepad": "notepad", "paint": "mspaint",
            "explorer": "explorer", "file explorer": "explorer",
            "cmd": "cmd", "terminal": "wt",
        }
        target = next((a for a in apps if a in p), None)
        if target:
            exe = apps[target]
            try:
                subprocess.Popen(f"start {exe}", shell=True)
                return f"Opening {target.replace('file explorer', 'File Explorer')} for you, sir."
            except Exception:
                return f"I couldn't open {target}, sir."
        return None

    m = re.search(r"open (?:the )?website (.+)", p)
    if m or re.search(r"go to (.+)", p):
        site = (m.group(1) if m else re.search(r"go to (.+)", p).group(1)).strip()
        site = re.sub(r"(please|brandon|bradd|jarvis|dot com|dot net)$", "", site).strip()
        if "." not in site:
            site += ".com"
        webbrowser.open(f"https://{site}")
        return f"Opening {site} in your browser, sir."

    if "search" in p or "google" in p:
        query = re.sub(r"(search|google|for|the web|please|brandon|bradd|jarvis)", "", p).strip()
        if query:
            webbrowser.open(f"https://www.google.com/search?q={requests.utils.quote(query)}")
            return f"Searching for {query}, sir."
        return "What would you like me to search for?"

    if "play" in p and ("youtube" in p or re.search(r"play .+ on", p)):
        query = re.sub(r"(play|on youtube|on yt|please|brandon|bradd|jarvis)", "", p).strip()
        webbrowser.open(f"https://www.youtube.com/results?search_query={requests.utils.quote(query)}")
        return f"Pulling up {query} on YouTube, sir."

    if "joke" in p:
        try:
            data = requests.get("https://official-joke-api.appspot.com/random_joke", timeout=5).json()
            return f"{data['setup']} ... {data['punchline']}"
        except Exception:
            return "I would tell you a joke about the Avengers, but I'm afraid they might assemble."

    if p.startswith("remember that ") or " remember " in p:
        fact = p.split("remember", 1)[1].replace("that", "").strip(" .")
        memory = load_memory()
        memory.append({"fact": fact, "time": datetime.now().isoformat()})
        save_memory(memory)
        return f"Noted, sir: {fact}."

    if "what do you remember" in p or "what did i tell you" in p:
        memory = load_memory()
        if memory:
            latest = "; ".join(m["fact"] for m in memory[-3:])
            return f"You told me: {latest}."
        return "You haven't told me anything worth remembering yet, sir."

    if "battery" in p:
        try:
            out = subprocess.check_output(
                ["powershell", "-Command",
                 "(Get-CimInstance Win32_Battery).EstimatedChargeRemaining"],
                text=True, timeout=5).strip()
            return f"Your battery is at {out} percent, sir."
        except Exception:
            return "I can't read the battery status on this machine."

    if re.search(r"\b(shutdown|shut down|power off|restart|reboot)\b", p) or (
        "lock" in p and "computer" in p
    ) or "abort shutdown" in p:
        if _DESTRUCTIVE_ENABLED:
            action = "shutdown" if re.search(r"shutdown|shut down|power off", p) else (
                "restart" if re.search(r"restart|reboot", p) else "lock"
            )
            desc = {
                "shutdown": "power down this machine",
                "restart": "restart this machine",
                "lock": "lock your workstation",
            }[action]
            return _request_confirm(action, desc, wake_heard=wake_heard)
        return (
            "That command is disabled, sir. I no longer power down, "
            "restart, or lock this machine on a voice command."
        )

    if re.search(r"\b(bye|goodbye|good night|see you|farewell)\b", p):
        return "__EXIT__"

    return None  # not a built-in command → AI brain


def load_memory() -> list:
    try:
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def save_memory(memory: list) -> None:
    with open(MEMORY_FILE, "w", encoding="utf-8") as f:
        json.dump(memory, f, indent=2)


def active_session(recognizer, source, seed_text: str | None, timeout: int = 30) -> None:
    """After wake word: keep listening and answering for `timeout` seconds."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        text = listen(recognizer, source, always_on=True)
        if not text:
            continue
        if _contains_wake(text):
            speak("Yes, sir?")
            continue
        reply = handle_command(text, wake_heard=True)
        if reply == "__EXIT__":
            _log(text, "exit")
            speak("Powering down. It was a pleasure, sir.")
            sys.exit(0)
        if reply is None:
            clean = _strip_wake(text) or text
            answer = brain.ask(clean, history=list(HISTORY))
            _remember_turn(clean, answer)
            _log(text, "brain")
            speak(answer)
        else:
            _log(text, "command")
            speak(reply)


def main() -> None:
    always_on = "--always" in sys.argv
    text_mode = "--text" in sys.argv

    tts.warmup()
    speak(f"{NAME} online. Brain: {brain.backend_name()}. How may I assist you, sir?")

    if text_mode:
        print(f"\nText mode — type commands, 'exit' to quit.\n")
        while True:
            text = input("YOU: ").strip().lower()
            if not text:
                continue
            if text in ("exit", "quit"):
                speak("Powering down. Goodbye, sir.")
                break
            reply = handle_command(text)  # text mode: no wake word → wake_heard=False
            if reply == "__EXIT__":
                _log(text, "exit")
                speak("Powering down. Goodbye, sir.")
                break
            if reply is None:
                answer = brain.ask(text, history=list(HISTORY))
                _remember_turn(text, answer)
                _log(text, "brain")
                speak(answer)
            else:
                _log(text, "command")
                speak(reply)
        return

    recognizer = sr.Recognizer()
    source = sr.Microphone()
    with source:
        recognizer.adjust_for_ambient_noise(source, duration=1)

    # Real wake-word engine if a trained model/key exists; else continuous STT.
    detector = None if always_on else wakeword.create_detector()

    while True:
        try:
            if detector is not None:
                # Local wake-word detection — no transcription until triggered.
                if not detector.listen(timeout=8):
                    continue
                speak("Yes, sir?")
                active_session(recognizer, source, None)
                continue

            text = listen(recognizer, source, always_on=always_on)
        except KeyboardInterrupt:
            speak("Shutting down, sir.")
            break
        if text is None:
            continue

        # Wake word present? → active session.
        if _contains_wake(text):
            speak("Yes, sir?")
            active_session(recognizer, source, text)
            continue

        if always_on:
            reply = handle_command(text)
            if reply == "__EXIT__":
                _log(text, "exit")
                speak("Powering down. Goodbye, sir.")
                break
            if reply is None:
                answer = brain.ask(text, history=list(HISTORY))
                _remember_turn(text, answer)
                _log(text, "brain")
                speak(answer)
            else:
                _log(text, "command")
                speak(reply)


if __name__ == "__main__":
    main()
