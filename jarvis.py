"""Alfred — polite British butler-style voice assistant for Windows.

Usage:
    python jarvis.py            # wake-phrase mode ("Hey Alfred" to activate)
    python jarvis.py --always   # always listening, no wake phrase needed
    python jarvis.py --text     # type commands instead of speaking
    python jarvis.py --list-mics# show available microphones and exit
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
import wake
import wakeword

NAME = config.ASSISTANT_NAME
MEMORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory.json")
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "command_log.jsonl")

# Destructive voice commands (shutdown/restart/lock) are DISABLED.
# Flip to True only after the confirmation gate below is battle-tested.
_DESTRUCTIVE_ENABLED = False

# Last 16 messages = 8 user/assistant turns of conversation history.
HISTORY = deque(maxlen=16)

# Pending destructive action awaiting confirmation.
# Rules: 10-second window, and the request must have come after a wake phrase.
PENDING = {"action": None, "expires": 0.0, "wake_heard": False}
CONFIRM_WORDS = ("confirm", "yes", "do it", "proceed", "go ahead", "affirmative")
CANCEL_WORDS = ("cancel", "no", "abort", "never mind", "stop", "negative")

LOG_MAX_BYTES = 1024 * 1024  # rotate at ~1 MB, keep newest half

_CALIBRATE_RE = re.compile(r"\b(recalibrat|calibrat)\w*\b")


def _log(heard: str, action: str) -> None:
    """Append a JSON line: timestamp, heard text, matched action."""
    try:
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
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass


def speak(text: str) -> None:
    """Speak text aloud (neural voice w/ SAPI fallback), also print it.

    Blocking: the microphone is only opened inside listen(), so Alfred's
    own voice is never captured while he speaks.
    """
    if text == "__EXIT__":
        return
    tts.speak(text)


def _remember_turn(user_text: str, reply: str) -> None:
    HISTORY.append({"role": "user", "content": user_text})
    HISTORY.append({"role": "assistant", "content": reply})


def _list_microphones() -> None:
    """Print every input-capable microphone with its device index."""
    try:
        import pyaudio
        pa = pyaudio.PyAudio()
        found = False
        for i in range(pa.get_device_count()):
            info = pa.get_device_info_by_index(i)
            if info["maxInputChannels"] > 0:
                print(f"{i}: {info['name']}")
                found = True
        pa.terminate()
        if not found:
            print("No input devices found.")
    except Exception as e:
        print(f"Could not list microphones: {e}")


def _default_input_index(pa) -> int | None:
    fn = getattr(pa, "get_default_input_device_info", None)
    if fn:
        try:
            return fn()["index"]
        except Exception:
            pass
    for i in range(pa.get_device_count()):
        info = pa.get_device_info_by_index(i)
        if info["maxInputChannels"] > 0:
            return i
    return None


def _mic_label(index: int | None) -> str:
    """Human-readable name for the selected microphone."""
    try:
        import pyaudio
        pa = pyaudio.PyAudio()
        idx = index if index is not None else _default_input_index(pa)
        name = pa.get_device_info_by_index(idx)["name"] if idx is not None else "unknown"
        pa.terminate()
        return f"{name} (index {idx})"
    except Exception:
        return "system default"


def make_source():
    if config.MIC_INDEX is not None:
        return sr.Microphone(device_index=config.MIC_INDEX)
    return sr.Microphone()


def listen(recognizer: sr.Recognizer, source: sr.Microphone, always_on: bool) -> str | None:
    """Listen once. Returns transcript (lowercased) or None, with status printed."""
    try:
        with source:
            if not always_on:
                print("\n[Listening for wake phrase...]")
            recognizer.adjust_for_ambient_noise(source, duration=0.5)
            audio = recognizer.listen(source, timeout=8, phrase_time_limit=6)
        text = recognizer.recognize_google(audio).lower().strip()
    except sr.WaitTimeoutError:
        print("[no speech detected]")
        return None
    except sr.UnknownValueError:
        print("[speech detected but not understood]")
        return None
    except sr.RequestError as e:
        print(f"[STT error: {e}]")
        speak("My speech systems are having trouble reaching the network, sir.")
        return None
    print(f"YOU: {text}")
    return text


def recalibrate(recognizer: sr.Recognizer, source: sr.Microphone) -> None:
    """Re-run ambient-noise calibration (works for laptop mic or headset)."""
    with source:
        recognizer.adjust_for_ambient_noise(source, duration=1.5)
    print(f"[calibrated — energy threshold: {recognizer.energy_threshold:.0f}]")


def _request_confirm(action: str, description: str, wake_heard: bool) -> str:
    """Arm a destructive action. Refuses unless wake phrase was heard first."""
    if not wake_heard:
        return "That command requires the wake phrase first, sir. I don't take destructive orders without it."
    PENDING.update(action=action, expires=time.time() + 10, wake_heard=True)
    return f"Sir, this will {description}. Say 'confirm' within ten seconds, or 'cancel'."


def _run_confirmed(action: str) -> str:
    PENDING.update(action=None, expires=0.0, wake_heard=False)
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

    wake_heard: True only when the utterance arrived inside a wake-phrase session.
    """
    p = text.strip().lower()

    # --- confirmation gate for destructive commands ---
    if PENDING["action"]:
        if time.time() > PENDING["expires"]:
            PENDING.update(action=None, expires=0.0, wake_heard=False)
        elif not PENDING["wake_heard"]:
            PENDING.update(action=None, expires=0.0, wake_heard=False)
            return "Confirmation ignored — no wake phrase was heard for that request, sir."
        elif any(w in p for w in CANCEL_WORDS):
            PENDING.update(action=None, expires=0.0, wake_heard=False)
            return "Cancelled, sir. Standing down."
        elif any(w in p for w in CONFIRM_WORDS):
            return _run_confirmed(PENDING["action"])
        else:
            return "Pending confirmation, sir — say 'confirm' or 'cancel'."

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
        site = re.sub(r"(please|alfred|alfie|alfredo|dot com|dot net)$", "", site).strip()
        if "." not in site:
            site += ".com"
        webbrowser.open(f"https://{site}")
        return f"Opening {site} in your browser, sir."

    if "search" in p or "google" in p:
        query = re.sub(r"(search|google|for|the web|please|alfred|alfie|alfredo)", "", p).strip()
        if query:
            webbrowser.open(f"https://www.google.com/search?q={requests.utils.quote(query)}")
            return f"Searching for {query}, sir."
        return "What would you like me to search for?"

    if "play" in p and ("youtube" in p or re.search(r"play .+ on", p)):
        query = re.sub(r"(play|on youtube|on yt|please|alfred|alfie|alfredo)", "", p).strip()
        webbrowser.open(f"https://www.youtube.com/results?search_query={requests.utils.quote(query)}")
        return f"Pulling up {query} on YouTube, sir."

    if "joke" in p:
        try:
            data = requests.get("https://official-joke-api.appspot.com/random_joke", timeout=5).json()
            return f"{data['setup']} ... {data['punchline']}"
        except Exception:
            return "I was going to tell you a joke about the Avengers, sir, but I fear they might assemble."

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
            "That command is disabled, sir. I don't power down, "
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


def process_text(text: str, wake_heard: bool) -> tuple[str, str]:
    """Route one utterance: built-in command or AI brain.

    Returns (reply, action) where action is 'command', 'brain', or 'exit'.
    """
    reply = handle_command(text, wake_heard=wake_heard)
    if reply == "__EXIT__":
        return "__EXIT__", "exit"
    if reply is None:
        answer = brain.ask(text, history=list(HISTORY))
        _remember_turn(text, answer)
        return answer, "brain"
    return reply, "command"


def _session_utterance(recognizer, source, text: str) -> None:
    """Handle one utterance inside an active session (wake phrase already stripped)."""
    if _CALIBRATE_RE.search(text):
        recalibrate(recognizer, source)
        speak("Microphone recalibrated, sir. Do continue.")
        _log(text, "calibrate")
        return

    reply, action = process_text(text, wake_heard=True)
    _log(text, action)
    if action == "exit":
        speak("Powering down. It was a pleasure, sir.")
        sys.exit(0)
    speak(reply)


def active_session(recognizer, source, first: str | None = None, timeout: int = 30) -> None:
    """After wake phrase: keep listening and answering for `timeout` seconds."""
    deadline = time.time() + timeout
    pending = first
    while time.time() < deadline:
        if pending is not None:
            text, pending = pending, None
        else:
            text = listen(recognizer, source, always_on=True)
            if not text:
                continue
        # Re-arming with the wake phrase extends the session window.
        matched, remainder = wake.detect_wake(text, session_active=True)
        if matched and not remainder:
            speak("Yes, sir?")
            _log(text, "wake")
            deadline = time.time() + timeout
            continue
        if matched:
            text = remainder
        _session_utterance(recognizer, source, text)


def _voice_loop(recognizer, source, always_on: bool) -> None:
    """Main voice loop shared by wake-phrase and always-on modes."""
    detector = None if always_on else wakeword.create_detector()

    while True:
        try:
            if detector is not None:
                # Local wake-word engine — no transcription until triggered.
                if not detector.listen(timeout=8):
                    continue
                speak("Yes, sir?")
                active_session(recognizer, source)
                continue

            text = listen(recognizer, source, always_on=always_on)
        except KeyboardInterrupt:
            speak("Shutting down, sir.")
            break
        if text is None:
            continue

        if always_on:
            # Every utterance is fair game; wake phrase still gets stripped.
            matched, remainder = wake.detect_wake(text, session_active=False)
            if matched and not remainder:
                speak("Yes, sir?")
                _log(text, "wake")
                continue
            if matched:
                text = remainder
            if _CALIBRATE_RE.search(text):
                recalibrate(recognizer, source)
                speak("Microphone recalibrated, sir. Do continue.")
                _log(text, "calibrate")
                continue
            reply, action = process_text(text, wake_heard=matched)
            _log(text, action)
            if action == "exit":
                speak("Powering down. Goodbye, sir.")
                break
            speak(reply)
            continue

        # Wake-phrase mode: ignore everything that isn't "Hey Alfred".
        matched, remainder = wake.detect_wake(text, session_active=False)
        if matched:
            speak("Yes, sir?")
            _log(text, "wake")
            active_session(recognizer, source, first=remainder or None)
        else:
            print("[ignored — no wake phrase]")
            _log(text, "ignored")


def main() -> None:
    always_on = "--always" in sys.argv
    text_mode = "--text" in sys.argv

    if "--list-mics" in sys.argv:
        _list_microphones()
        return

    tts.warmup()
    speak(f"{NAME} online. Brain: {brain.backend_name()}. How may I assist you, sir?")

    if text_mode:
        print("\nText mode — type commands, 'exit' to quit.\n")
        while True:
            text = input("YOU: ").strip().lower()
            if not text:
                continue
            if text in ("exit", "quit"):
                _log(text, "exit")
                speak("Powering down. Goodbye, sir.")
                break
            matched, remainder = wake.detect_wake(text, session_active=False)
            if matched and not remainder:
                speak("Yes, sir?")
                _log(text, "wake")
                continue
            if matched:
                text = remainder
            reply, action = process_text(text, wake_heard=matched)
            _log(text, action)
            if action == "exit":
                speak("Powering down. Goodbye, sir.")
                break
            speak(reply)
        return

    recognizer = sr.Recognizer()
    source = make_source()
    print(f"Microphone: {_mic_label(config.MIC_INDEX)}")
    print("Calibrating for ambient noise — please stay quiet for a moment...")
    with source:
        recognizer.adjust_for_ambient_noise(source, duration=1)
    print(f"[energy threshold: {recognizer.energy_threshold:.0f}]")

    _voice_loop(recognizer, source, always_on)


if __name__ == "__main__":
    main()
