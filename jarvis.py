"""Alfred — a friendly voice assistant for Windows.

Usage:
    python jarvis.py            # wake-phrase mode ("Hey Alfred" to activate)
    python jarvis.py --always   # always listening, no wake phrase needed
    python jarvis.py --text     # type commands instead of speaking
    python jarvis.py --list-mics# show available microphones and exit
    python jarvis.py --mic-meter# 10s: % of frames the VAD hears as voice
    python jarvis.py --models   # list the Gemini models your key can use
    python jarvis.py --models test ["question"] [model ...]  # compare them
"""

import difflib
import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from datetime import datetime
from typing import NamedTuple

import requests
import speech_recognition as sr

import brain
import config
import hud
import intelligence
import jarvis_features
import tools
import tts

import vad
import wake
import wakeword

NAME = config.ASSISTANT_NAME
HUD: hud.NullHud | hud.JarvisHud = hud.NullHud()
_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
_REPO_MEMORY_FILE = os.path.join(_REPO_ROOT, "memory.json")
MEMORY_FILE = (
    os.path.join(config.DATA_DIR, "memory.json")
    if getattr(config, "DATA_DIR", None)
    else _REPO_MEMORY_FILE
)
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "command_log.jsonl")

# Destructive voice commands (shutdown/restart/lock) are DISABLED.
# Flip to True only after the confirmation gate below is battle-tested.
_DESTRUCTIVE_ENABLED = False

# Last 16 messages = 8 user/assistant turns of conversation history.
HISTORY = deque(maxlen=16)

# Pending action awaiting confirmation.
# Rules: 15-second window, exact tool name, and argument hash.
PENDING = {
    "action": None,
    "tool": None,
    "arg_hash": None,
    "description": None,
    "args": {},
    "expires": 0.0,
    "wake_heard": False,
}
CONFIRM_WORDS = ("confirm", "yes", "yeah", "do it", "proceed", "go ahead", "affirmative", "சரி")
CANCEL_WORDS = ("cancel", "no", "abort", "never mind", "stop", "negative")


LOG_MAX_BYTES = 1024 * 1024  # rotate at ~1 MB, keep newest half

_CALIBRATE_RE = re.compile(r"\b(recalibrat|calibrat)\w*\b")
_LANG_RE = re.compile(
    r"\b(?:(?:speak|talk|(?:switch|change)(?:\s+(?:the\s+)?language)?|language|mode)(?:\s+(?:to|into|in))?)\s+(tamil|english)\b"
    r"|\b(tamil|english)\s+(?:mode|please|language)\b"
)
_SENTENCE_END = re.compile(r"[.!?…]+[\"')\]]*\s*")

# --- Web actions: only on an explicit request -------------------------------
# "google" and "search" used to be plain substring tests, so an ordinary
# question like "how did you open the google chrome" (logged 16:12:26) fell
# into the search branch and opened a Chrome tab, and "research" matched
# "search". These patterns are anchored at the start of the utterance (after
# optional filler words) and require an internet verb plus a target.
# No "ok"/"okay" in the filler list: "ok google what's my name" is a question,
# and it is the exact utterance that opened a Chrome tab in the 16:12 log.
_FILLER = r"(?:(?:please|hey|alfred|alfie|alfredo)\b[,\s]+)*"
_DOMAIN = r"(?:[a-z0-9-]+\.)+[a-z]{2,}"

_WEB_SEARCH = re.compile(
    r"^" + _FILLER + r"(?:"
    r"search\s+(?:the\s+web\s+|online\s+)?(?:google\s+)?(?:for\s+)?(?P<search>.+)"
    r"|google\s+(?P<google>.+)"
    r"|look\s+(?P<look>.+?)\s+up\s+on\s+google"
    r")$"
)
_OPEN_GOOGLE = re.compile(
    r"^" + _FILLER
    + r"(?:open|go\s+to|load)\s+(?:the\s+)?google(?:\s+dot\s+com|\s*\.com)?$"
)
_WEB_SITE = re.compile(
    r"^" + _FILLER + r"(?:"
    r"open\s+(?:the\s+)?(?:website|web\s*site|site|web\s*page|webpage)\s+(?P<named>.+)"
    r"|(?:open|go\s+to|visit)\s+(?P<domain>" + _DOMAIN + r")(?:\s+.*)?"
    r"|open\s+(?P<bare>[a-z0-9-]+)"
    r")$"
)
_YOUTUBE = re.compile(
    r"^" + _FILLER + r"(?:play|put\s+on)\s+(?P<query>.+?)\s+on\s+(?:youtube|yt)$"
)

# Which built-in pattern matched the last utterance (written to the log, so a
# surprise action can always be traced back to the rule that fired).
LAST_MATCH = {"rule": None, "url": None}

# UI language state: "speak tamil" / "speak english" switches both
# speech recognition and the neural voice.
LANG = {"stt": "en-US", "tts": config.JARVIS_VOICE}
LANG_PROFILES = {
    "english": {"stt": "en-US", "tts": config.JARVIS_VOICE},
    # Keep RyanNeural across all modes so voice aura stays consistent and natural.
    "tamil": {"stt": "ta-IN", "tts": config.JARVIS_VOICE},
}

# STT health counters — logged so we can tell mic problems from noise.
STT_STATS = {"not_understood": 0, "no_speech": 0, "errors": 0}

# Seconds the last successful transcription took, reported in the [timing] line.
LAST_TIMING = {"stt": None}


class ListenResult(NamedTuple):
    """Outcome of one listen: the transcript (or None) and why it ended."""

    text: str | None
    reason: str  # heard | empty_transcript | not_understood | timeout_no_speech | stt_error


def _log(heard: str, action: str, **extra) -> None:
    """Append a JSON line: timestamp, heard text, matched action (plus extras)."""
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
        entry.update(extra)
        # Belt and braces: nothing written to the log may carry the API key.
        line = brain._redact(json.dumps(entry))
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _log_listen(capture, reason: str, stt: float | None = None) -> None:
    """One record per listen in command_log.jsonl: measurements, not words.

    engine, how long the speech lasted, how long the listen lasted, why the
    phrase ended and how long STT took — so two sessions can be compared later
    without the log ever carrying what was said.
    """
    if capture is None:
        engine, ended, speech, total = None, None, None, None
    else:
        engine, ended = capture.engine, capture.end_reason
        total = round(capture.elapsed, 3)
        if capture.speech_start is None or capture.speech_end is None:
            speech = None  # the energy fallback cannot say where speech began
        else:
            speech = round(capture.speech_end - capture.speech_start, 3)
    _log("", "listen", engine=engine, speech_s=speech, listen_s=total,
         ended=ended, stt_s=None if stt is None else round(stt, 3),
         result=reason)


def _rule(name: str) -> None:
    """Name the built-in pattern that matched this utterance."""
    LAST_MATCH.update(rule=name)


def _web(rule: str, url: str) -> None:
    """Open a browser tab, announcing which pattern asked for it."""
    LAST_MATCH.update(rule=rule, url=url)
    print(f"[web] rule={rule} url={url}")
    webbrowser.open(url)


_LIVE_AUDIO: dict[str, object] = {"recognizer": None, "source": None}
_BARGE_STOP_RE = re.compile(
    r"^(?:hey\s+)?(?:alfred|jarvis)?[,:\s]*(?:please\s+)?"
    r"(?:stop(?:\s+talking|\s+speaking|\s+it|\s+now|\s+please)?|"
    r"shut\s+up|be\s+quiet|quiet|cancel|pause|enough)\b",
    re.IGNORECASE,
)


def is_barge_stop_command(text: str) -> bool:
    """Return True if a short mid-speech utterance is an explicit voice stop/interrupt order."""
    clean = " ".join((text or "").split()).strip(" .,!?")
    return bool(clean and _BARGE_STOP_RE.match(clean))


def _ack_voice_stop() -> None:
    """Speak and log the exact user-requested stop confirmation after voice barge-in."""
    ack = "As you say stop, I stopped it."
    tts.clear_stop()
    HUD.append_chat("assistant", ack)
    HUD.set_status("speaking", ack, pending_confirm=bool(PENDING.get("action")))
    tts.speak(ack)
    HUD.set_status("online", ack, pending_confirm=bool(PENDING.get("action")))


from contextlib import contextmanager


@contextmanager
def _barge_in_guard(enabled: bool):
    """Listen in the background during TTS so saying 'stop' halts speech immediately."""
    voice_stopped = threading.Event()
    recognizer = _LIVE_AUDIO.get("recognizer")
    source = _LIVE_AUDIO.get("source")
    disabled_env = os.getenv("ALFRED_DISABLE_BARGE_IN", "").strip().lower() in ("1", "true", "yes")
    active = (
        bool(enabled)
        and not os.getenv("PYTEST_CURRENT_TEST")
        and not disabled_env
        and not HUD.is_voice_muted()
        and recognizer is not None
        and source is not None
    )
    if not active:
        yield voice_stopped
        return

    stop_monitor = threading.Event()

    def _barge_loop() -> None:
        raw_thresh = float(getattr(recognizer, "energy_threshold", 350) or 350)
        barge_min_rms = min(850.0, max(config.VAD_MIN_RMS * 1.3, raw_thresh * 1.35))
        while (
            not stop_monitor.is_set()
            and not tts.is_stopped()
            and not voice_stopped.is_set()
            and not HUD.is_dismissed()
        ):
            try:
                cap = vad.capture(
                    source,
                    timeout=0.9,
                    phrase_limit=1.5,
                    hangover=0.28,
                    aggressiveness=3,
                    min_rms=barge_min_rms,
                    extend_min_run=2,
                    should_stop=lambda: stop_monitor.is_set() or tts.is_stopped() or HUD.is_dismissed(),
                )
            except sr.WaitTimeoutError:
                continue
            except Exception:
                break
            if stop_monitor.is_set() or tts.is_stopped() or cap.end_reason == "cancelled":
                break
            audio = cap.audio
            empty = isinstance(audio, sr.AudioData) and not audio.get_raw_data()
            speech_s = (
                (cap.speech_end - cap.speech_start)
                if (cap.speech_start is not None and cap.speech_end is not None)
                else None
            )
            if empty or (speech_s is not None and speech_s < 0.14):
                continue
            try:
                heard = _transcribe_audio(recognizer, audio, speech_seconds=speech_s)
            except Exception:
                continue
            if is_barge_stop_command(heard):
                print(f"\n[barge-in heard: {heard!r} -> stopping]")
                voice_stopped.set()
                tts.stop_speaking()
                break

    worker = threading.Thread(target=_barge_loop, daemon=True)
    worker.start()
    try:
        yield voice_stopped
    finally:
        stop_monitor.set()
        worker.join(timeout=1.8)


def speak(text: str, *, allow_barge: bool = True) -> None:
    """Speak text aloud (neural voice w/ SAPI fallback), also print it."""
    if text == "__EXIT__" or HUD.is_dismissed():
        return
    HUD.set_status("speaking", text, pending_confirm=bool(PENDING.get("action")))
    barge_stopped = threading.Event()
    if allow_barge and len(text or "") > 65:
        with _barge_in_guard(True) as barge_stopped:
            tts.speak(text)
    else:
        tts.speak(text)
    if barge_stopped.is_set():
        _ack_voice_stop()
        return
    HUD.set_status("online", text, pending_confirm=bool(PENDING.get("action")))


def speak_clip(clip) -> str:
    """Play one already-prefetched sentence (blocks until it finishes)."""
    return tts.play_clip(clip)


def _auto_capture_memory_fact(user_text: str) -> str | None:
    clean = " ".join((user_text or "").split()).strip()
    if not clean or len(clean) > 180 or "?" in clean:
        return None
    for pat, prefix in (
        (r"^(?:always\s+)?call\s+me\s+([A-Za-z][A-Za-z\s.'-]{1,40})$", "Call the user "),
        (r"^my\s+name\s+is\s+([A-Za-z][A-Za-z\s.'-]{1,40})$", "User's name is "),
        (r"^i\s+prefer\s+(.{4,120})$", "User prefers "),
    ):
        m = re.match(pat, clean, re.IGNORECASE)
        if m:
            val = m.group(1).strip().rstrip(".")
            candidate = f"{prefix}{val}"
            if len(val) >= 2 and not _is_sensitive_secret(val) and not _is_garble_memory_fact(candidate):
                return candidate
    return None


_ACTIVE_SESSION_ID: list[str] = [""]


def _backend_app_module(name: str):
    backend_dir = os.path.join(_REPO_ROOT, "backend")
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)
    import importlib

    return importlib.import_module(f"app.{name}")


def _ensure_desktop_session_id() -> str:
    if not _ACTIVE_SESSION_ID[0]:
        _ACTIVE_SESSION_ID[0] = f"desktop_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    return _ACTIVE_SESSION_ID[0]


def _save_turn_to_shared_db(
    user_text: str,
    reply: str,
    *,
    session_id: str | None = None,
) -> str | None:
    if not user_text and not reply:
        return session_id or _ACTIVE_SESSION_ID[0] or None
    db = _backend_app_module("db")
    db.init_db()
    sid = session_id or _ensure_desktop_session_id()
    db.touch_session(sid, title_hint=user_text or "Desktop chat", mode="auto")
    if user_text:
        db.save_message(sid, "user", user_text)
    if reply:
        db.save_message(sid, "assistant", reply)
    return sid


def _sync_sessions_to_hud() -> list[dict]:
    try:
        db = _backend_app_module("db")
        db.init_db()
        sessions = db.list_sessions(limit=25)
        HUD.set_sessions(sessions, _ACTIVE_SESSION_ID[0])
        return sessions
    except Exception:
        return []


def _switch_desktop_session(session_id: str) -> bool:
    sid = (session_id or "").strip()
    if not sid:
        return False
    db = _backend_app_module("db")
    db.init_db()
    msgs = db.get_full_history(sid, limit=60)
    HISTORY.clear()
    for m in msgs[-(brain.MAX_HISTORY_TURNS * 2):]:
        role = str(m.get("role") or "")
        content = str(m.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            HISTORY.append({"role": role, "content": content})
    _ACTIVE_SESSION_ID[0] = sid
    sessions = db.list_sessions(limit=40)
    title = next((s.get("title") or "" for s in sessions if s.get("session_id") == sid), "")
    HUD.load_transcript(msgs, title)
    HUD.set_sessions(sessions, sid)
    if msgs and msgs[-1].get("role") == "assistant":
        _LAST_FULL_REPLY[0] = str(msgs[-1].get("content") or "")
    return True


def _remember_turn(user_text: str, reply: str) -> None:
    HISTORY.append({"role": "user", "content": user_text})
    HISTORY.append({"role": "assistant", "content": reply})
    if os.getenv("PYTEST_CURRENT_TEST"):
        return
    try:
        _save_turn_to_shared_db(user_text, reply)
        _sync_sessions_to_hud()
    except Exception:
        pass
    fact = _auto_capture_memory_fact(user_text)
    if not fact:
        return
    try:
        memory = load_memory()
        match_item, kind = intelligence.find_duplicate_or_conflict(memory, fact, text_key="fact")
        if kind == "conflict" and match_item is not None:
            for item in memory:
                if item is match_item:
                    item["fact"] = fact
                    item["time"] = datetime.now().isoformat()
                    break
            save_memory(memory)
        elif kind is None:
            memory.append({"fact": fact, "category": "personal", "time": datetime.now().isoformat()})
            save_memory(memory)
    except Exception:
        pass


def _models_mode(argv: list[str]) -> None:
    """`--models` lists Gemini models the key can use; `--models test` times them.

    Usage:
        python jarvis.py --models
        python jarvis.py --models test ["question"] [model ...]
    """
    rest = [a for a in argv[1:] if a != "--models"]
    if not rest:
        try:
            names = brain.list_gemini_models()
        except Exception as exc:
            print(f"Couldn't list Gemini models: {brain._redact(str(exc))}")
            return
        print(f"{len(names)} text models this key can use "
              f"(active: {brain.GEMINI_MODEL}):")
        for name in names:
            mark = "*" if name == brain.GEMINI_MODEL else " "
            print(f" {mark} {name}")
        print("\nCompare them: python jarvis.py --models test \"what is an API\"")
        return

    if rest[0] != "test":
        print('Usage: python jarvis.py --models | --models test ["question"] [model ...]')
        return

    args = rest[1:]
    prompt = args[0] if args else brain.DEFAULT_BENCH_PROMPT
    models = args[1:]
    if not models:
        try:
            models = brain.default_bench_models()
        except Exception as exc:
            print(f"Couldn't list Gemini models: {brain._redact(str(exc))}")
            return

    print(f"Question: {prompt}")
    print(f"Timing {len(models)} model(s); each row prints when it finishes.\n")
    results = []
    for model in models:
        result = brain.bench_model(model, prompt)
        results.append(result)
        if result["error"]:
            print(f"{model:<32} FAILED  {result['error']}", flush=True)
            continue
        print(f"{model:<32} ttft={result['ttft']:.2f}s "
              f"total={result['total']:.2f}s "
              f"chars={result['chars']}", flush=True)
        print(f"    {result['reply']}", flush=True)

    ok = sorted((r for r in results if not r["error"]), key=lambda r: r["ttft"])
    if ok:
        print("\nFastest first:")
        for r in ok:
            print(f"  {r['ttft']:.2f}s to first token  {r['total']:.2f}s total  {r['model']}")
    failed = [r["model"] for r in results if r["error"]]
    if failed:
        print(f"\nFailed: {', '.join(failed)}")
    print(f"\nSet GEMINI_MODEL in .env to the one you like ({brain.GEMINI_MODEL} now).")


def _back(value, unit: str = "s") -> str:
    """Seconds with two decimals, counts as whole numbers."""
    if value is None:
        return "n/a"
    return f"{value:.2f}s" if unit == "s" else f"{value:.0f}"


def _compare_mode(argv: list[str]) -> None:
    """`--compare [model ...] [runs=N]`: 4 prompts x N runs, medians + answers.

    Not a voice turn: no 1-3 sentence system prompt, temperature 0, and room
    for 1024 tokens so long answers can actually stream.
    """
    args = [a for a in argv[1:] if a != "--compare"]
    runs = 3
    models = []
    for arg in args:
        if arg.startswith("runs="):
            try:
                runs = max(1, int(arg.split("=", 1)[1]))
            except ValueError:
                print(f"Ignoring bad option {arg!r}")
        else:
            models.append(arg)
    models = models or list(brain.BENCH_MODELS)
    try:  # Tamil answers on a cp1252 console
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    print(f"Models ({len(models)}): {', '.join(models)}")
    print(f"Prompts: {', '.join(key for key, _ in brain.BENCH_PROMPTS)}")
    print(f"{runs} runs each, temperature 0, no voice system prompt.\n",
          flush=True)

    def show(row) -> None:
        print(f"{row['model']:<24} {row['prompt']:<10} "
              f"ttft={_back(row['ttft'])} total={_back(row['total'])} "
              f"chunks={_back(row['chunks'], '')} "
              f"chars={_back(row['chars'], '')} "
              f"ok={row['ok']}/{len(row['attempts'])}", flush=True)

    rows = brain.bench_matrix(models, runs=runs, on_row=show)

    print("\n== Answers (first good run of each) ==")
    for row in rows:
        first = next((a for a in row["attempts"] if a["error"] is None), None)
        if first is None:
            print(f"\n### {row['model']} / {row['prompt']}: FAILED")
            for attempt in row["attempts"]:
                print(f"    {attempt['error']}")
            continue
        print(f"\n### {row['model']} / {row['prompt']} "
              f"(chunks={first['chunks']}, "
              f"{first['ttft']:.2f}s first token, "
              f"{first['total']:.2f}s total)")
        print(first["reply"])

    print("\n== Per model (median of every successful run) ==")
    for model in models:
        attempts = [a for row in rows if row["model"] == model
                    for a in row["attempts"] if a["error"] is None]
        runs_total = sum(len(row["attempts"]) for row in rows
                         if row["model"] == model)
        print(f"{model:<24} "
              f"ttft={_back(brain._median(a['ttft'] for a in attempts))} "
              f"total={_back(brain._median(a['total'] for a in attempts))} "
              f"chars={_back(brain._median(a['chars'] for a in attempts), '')} "
              f"ok={len(attempts)}/{runs_total}")

    print("\n== Chunking: does a long answer stream in pieces? ==")
    for row in rows:
        ok = [a for a in row["attempts"] if a["error"] is None]
        if not ok:
            print(f"{row['model']:<24} {row['prompt']:<10} n/a (failed)")
            continue
        counts = sorted(a["chunks"] for a in ok)
        verdict = ("one piece" if counts[-1] == 1
                   else f"up to {counts[-1]} pieces")
        print(f"{row['model']:<24} {row['prompt']:<10} "
              f"chunks={counts} -> {verdict}")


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


def make_source(sample_rate: int | None = 16000) -> sr.Microphone:
    """Open microphone, preferring 16000 Hz for VAD, then 48000, 32000, then default."""
    rates_to_try = [sample_rate] if sample_rate else []
    for r in (16000, 48000, 32000):
        if r not in rates_to_try:
            rates_to_try.append(r)
    rates_to_try.append(None)

    for rate in rates_to_try:
        try:
            if config.MIC_INDEX is not None:
                return sr.Microphone(device_index=config.MIC_INDEX, sample_rate=rate)
            return sr.Microphone(sample_rate=rate)
        except Exception:
            continue
    if config.MIC_INDEX is not None:
        return sr.Microphone(device_index=config.MIC_INDEX)
    return sr.Microphone()


def check_vad_status(source) -> str:
    """Return 'VAD ready: <rate> Hz' or the exact reason it is unavailable."""
    if not config.VAD_ENABLED:
        return "VAD unavailable: disabled in configuration (VAD_ENABLED=0)"
    try:
        vad.classifier(config.VAD_AGGRESSIVENESS)
    except Exception as exc:
        return f"VAD unavailable: {exc}"

    rate = getattr(source, "SAMPLE_RATE", 16000)
    width = getattr(source, "SAMPLE_WIDTH", 2)
    if width != 2:
        return f"VAD unavailable: 16-bit audio required, got {width * 8}-bit"
    if rate not in vad.SUPPORTED_RATES:
        return f"VAD ready: {rate} Hz (resampled to 16000 Hz for webrtcvad)"
    return f"VAD ready: {rate} Hz"


def _mic_meter_seconds(argv: list[str]) -> float:
    """Seconds to measure, from `--mic-meter [seconds]` (default 10, 1-60)."""
    rest = [a for a in argv[1:] if a != "--mic-meter"]
    if not rest:
        return 10.0
    try:
        return max(1.0, min(60.0, float(rest[0])))
    except ValueError:
        print(f"Ignoring {rest[0]!r}; measuring for 10s "
              "(usage: python jarvis.py --mic-meter [seconds])")
        return 10.0


def _mic_meter(seconds: float = 10.0) -> int:
    """Print how much of the mic's audio the VAD calls voice, second by second.

    Quiet room: near 0%. Talk: it rises. This is your noise floor as the
    end-of-phrase detector sees it — no energy threshold, no guessing.
    """
    source = make_source()
    print(f"Microphone: {_mic_label(config.MIC_INDEX)}")
    print(check_vad_status(source))

    print(f"Measuring {seconds:.0f}s with webrtcvad "
          f"(aggressiveness {config.VAD_AGGRESSIVENESS}): "
          "stay quiet first, then talk.")


    def show(second: int, voiced: int, frames: int) -> None:
        share = 0.0 if not frames else 100.0 * voiced / frames
        print(f"[mic-meter] t={second:>2}s voiced={share:5.1f}% "
              f"({voiced}/{frames} frames)", flush=True)

    try:
        result = vad.meter(make_source(), seconds=seconds,
                           aggressiveness=config.VAD_AGGRESSIVENESS,
                           on_second=show)
    except vad.Unavailable as exc:
        print(f"Can't measure: {exc}")
        return 1
    except Exception as exc:
        print(f"Can't measure: {type(exc).__name__}: {exc}")
        return 1
    print(f"[mic-meter] total voiced={result.percent:5.1f}% "
          f"({result.voiced}/{result.frames} frames over {result.seconds:.1f}s)")
    return 0


def clamp_energy(value: float) -> float:
    """Keep a calibrated threshold inside a range Alfred can still hear with."""
    return max(config.ENERGY_MIN, min(config.ENERGY_MAX, value))


def apply_listen_settings(recognizer: sr.Recognizer) -> None:
    """Apply the tunable listen settings once, not per listen."""
    recognizer.pause_threshold = config.PAUSE_THRESHOLD
    recognizer.dynamic_energy_threshold = config.DYNAMIC_ENERGY
    if not config.DYNAMIC_ENERGY:
        # Frozen threshold: no per-turn drift, so it stays honest.
        recognizer.energy_threshold = clamp_energy(recognizer.energy_threshold)


def calibrate(recognizer: sr.Recognizer, source: sr.Microphone,
              duration: float = 1.0) -> float:
    """Calibrate for ambient noise — startup and 'recalibrate' only."""
    with source:
        recognizer.adjust_for_ambient_noise(source, duration=duration)
    recognizer.energy_threshold = clamp_energy(recognizer.energy_threshold)
    return recognizer.energy_threshold


def _clock_time(wall: float) -> str:
    """Wall-clock time with milliseconds, for one listen's speech start/end."""
    return datetime.fromtimestamp(wall).strftime("%H:%M:%S.%f")[:-3]


def _capture_phrase(recognizer: sr.Recognizer, source: sr.Microphone,
                    timeout: float, phrase_limit: float,
                    hangover: float | None = None) -> "vad.Capture":
    """Record one phrase: voice activity first, energy only if that can't run.

    On real hardware microphones, webrtcvad is paired with aggressiveness=3, a
    calibrated minimum RMS floor, and a 5-frame (150ms) extension requirement so
    steady room/fan hiss cannot keep the mic open until phrase_limit.
    """
    effective_hangover = config.VAD_HANGOVER if hangover is None else hangover
    if config.VAD_ENABLED:
        try:
            is_real_mic = isinstance(source, sr.Microphone)
            aggr = config.VAD_AGGRESSIVENESS
            min_rms = 0.0
            ext_run = vad.MIN_RUN
            if is_real_mic:
                aggr = max(3, int(config.VAD_AGGRESSIVENESS))
                ext_run = config.VAD_EXTEND_RUN
                raw_thresh = getattr(recognizer, "energy_threshold", None)
                if isinstance(raw_thresh, (int, float)):
                    min_rms = min(500.0, max(config.VAD_MIN_RMS, float(raw_thresh) * 1.15))
                else:
                    min_rms = config.VAD_MIN_RMS
            return vad.capture(
                source,
                timeout=timeout,
                phrase_limit=phrase_limit,
                hangover=effective_hangover,
                aggressiveness=aggr,
                min_rms=min_rms,
                extend_min_run=ext_run,
                should_stop=HUD.is_dismissed,
            )
        except sr.WaitTimeoutError:
            raise
        except vad.Unavailable as exc:
            print(f"[listen] VAD unavailable: {exc} -> energy threshold")
        except Exception as exc:
            print(f"[listen] VAD failed: {type(exc).__name__}: {exc} -> energy threshold")
    started = time.time()
    with source:
        audio = recognizer.listen(source, timeout=timeout,
                                  phrase_time_limit=phrase_limit)
    return vad.Capture(
        audio=audio,
        speech_start=None,
        speech_end=None,
        end_reason=f"energy_pause({recognizer.pause_threshold:.2f}s)",
        elapsed=time.time() - started,
        engine="energy",
    )


def _listen_summary(recognizer: sr.Recognizer, phrase_limit: float, timeout: float,
                    reason: str, elapsed: float, stt: float | None = None,
                    capture: "vad.Capture | None" = None,
                    started_wall: float | None = None) -> str:
    """One line per listen: when speech started and stopped, and why it ended."""
    stt_part = f"stt={stt:.2f}s " if stt is not None else ""
    if capture is None:
        heard_part = "speech=n/a listen=n/a engine=n/a ended=n/a "
    else:
        if capture.speech_start is None or capture.speech_end is None:
            phrase = "speech=n/a "
        else:
            base = started_wall if started_wall is not None else time.time()
            phrase = (
                f"speech={_clock_time(base + capture.speech_start)}"
                f"->{_clock_time(base + capture.speech_end)} "
                f"({capture.speech_end - capture.speech_start:.2f}s) "
            )
        heard_part = (
            f"{phrase}listen={capture.elapsed:.2f}s "
            f"engine={capture.engine} ended={capture.end_reason} "
        )
    return (
        f"[listen] pause={recognizer.pause_threshold:.2f}s "
        f"phrase_limit={phrase_limit:.1f}s timeout={timeout:.1f}s "
        f"non_speaking={recognizer.non_speaking_duration:.2f}s "
        f"dyn_energy={recognizer.dynamic_energy_threshold} "
        f"energy={recognizer.energy_threshold:.0f} {heard_part}{stt_part}"
        f"-> {reason} ({elapsed:.1f}s)"
    )


_WHISPER_NOISE_PHANTOMS = {
    "thank you", "thanks", "thanks for watching", "you", "bye", "okay", "ok",
}


def _transcribe_audio(recognizer: sr.Recognizer, audio, speech_seconds: float | None = None) -> str:
    """Transcribe speech fast via Groq Whisper turbo when online, falling back to Google STT."""
    if not os.getenv("PYTEST_CURRENT_TEST") and brain.GROQ_API_KEY and hasattr(audio, "get_wav_data"):
        try:
            wav_bytes = audio.get_wav_data(convert_rate=16000, convert_width=2)
            lang_code = "ta" if LANG.get("stt") == "ta-IN" else "en"
            resp = requests.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {brain.GROQ_API_KEY}"},
                files={"file": ("speech.wav", wav_bytes, "audio/wav")},
                data={
                    "model": "whisper-large-v3-turbo",
                    "language": lang_code,
                    "prompt": "Alfred, Alfie, Antigravity, WhatsApp, Chrome, Microsoft Edge, ChatGPT, pause, Yasar.",
                },
                timeout=4.5,
            )
            if resp.status_code == 200:
                txt = (resp.json().get("text") or "").strip()
                norm = re.sub(r"[.!?,]+$", "", txt.lower()).strip()
                if speech_seconds is not None and speech_seconds < 0.55 and norm in _WHISPER_NOISE_PHANTOMS:
                    return ""
                if txt:
                    return txt
        except Exception:
            pass
    return recognizer.recognize_google(audio, language=LANG["stt"]) or ""


def listen(recognizer: sr.Recognizer, source: sr.Microphone, always_on: bool,
           timeout: float = 8, phrase_limit: float | None = None) -> ListenResult:
    """Listen once. Never recalibrates — that happens at startup / 'recalibrate'.

    Prints exactly one diagnostic line: the listen parameters and the reason
    this listen ended.
    """
    if phrase_limit is None:
        phrase_limit = config.PHRASE_TIME_LIMIT
    in_session = (phrase_limit == config.SESSION_PHRASE_TIME_LIMIT)
    hangover = config.SESSION_VAD_HANGOVER if in_session else config.VAD_HANGOVER
    orig_pause = getattr(recognizer, "pause_threshold", config.PAUSE_THRESHOLD)
    if not config.VAD_ENABLED and in_session:
        recognizer.pause_threshold = max(orig_pause, config.SESSION_PAUSE_THRESHOLD)
    if not always_on:
        print("\n[Listening for wake phrase...]")
    started = time.time()
    text = None
    reason = "unknown"
    speak_after = None
    stt_elapsed = None
    capture = None
    try:
        capture = _capture_phrase(recognizer, source, timeout, phrase_limit, hangover=hangover)
        audio = capture.audio
        empty = isinstance(audio, sr.AudioData) and not audio.get_raw_data()
        speech_s = (
            (capture.speech_end - capture.speech_start)
            if (capture and capture.speech_start is not None and capture.speech_end is not None)
            else None
        )
        # Skip tiny ambient noise clicks (< 0.22s) in live mode instead of wasting cloud STT calls.
        too_short_blip = (not os.getenv("PYTEST_CURRENT_TEST")) and (speech_s is not None and speech_s < 0.22)
        if empty or too_short_blip:
            # The window closed without meaningful voiced speech: nothing to send.
            reason = "timeout_no_speech" if empty else "not_understood"
            if empty:
                STT_STATS["no_speech"] += 1
            else:
                STT_STATS["not_understood"] += 1
        else:
            try:
                HUD.set_status("thinking", "Processing speech...")
                stt_started = time.time()
                text = _transcribe_audio(recognizer, audio, speech_seconds=speech_s)
                stt_elapsed = time.time() - stt_started
                LAST_TIMING["stt"] = stt_elapsed
                text = text.lower().strip()
                reason = "heard" if text else "empty_transcript"
            except sr.UnknownValueError:
                reason = "not_understood"
                STT_STATS["not_understood"] += 1
                _log("", "stt_not_understood")
            except sr.RequestError:
                reason = "stt_error"
                STT_STATS["errors"] += 1
                _log("", "stt_error")
                speak_after = "I can't reach the speech service — the network looks down."
    except sr.WaitTimeoutError:
        reason = "timeout_no_speech"
        STT_STATS["no_speech"] += 1

    print(_listen_summary(recognizer, phrase_limit, timeout, reason,
                          time.time() - started, stt_elapsed, capture, started))
    if getattr(recognizer, "pause_threshold", None) != orig_pause:
        recognizer.pause_threshold = orig_pause
    _log_listen(capture, reason, stt_elapsed)
    if text:
        print(f"YOU: {text}")
    if speak_after:
        speak(speak_after)
    return ListenResult(text or None, reason)


def recalibrate(recognizer: sr.Recognizer, source: sr.Microphone) -> None:
    """Re-run ambient-noise calibration (works for laptop mic or headset)."""
    threshold = calibrate(recognizer, source, duration=1.5)
    print(f"[calibrated once — energy threshold: {threshold:.0f} "
          f"(clamp {config.ENERGY_MIN:.0f}-{config.ENERGY_MAX:.0f})]")
    print(f"[listen] pause={recognizer.pause_threshold:.2f}s "
          f"phrase_limit={config.SESSION_PHRASE_TIME_LIMIT:.1f}s (in session) "
          f"non_speaking={recognizer.non_speaking_duration:.2f}s "
          f"dyn_energy={recognizer.dynamic_energy_threshold} "
          f"energy={recognizer.energy_threshold:.0f}")


def _request_confirm(action: str, description: str, wake_heard: bool,
                     args: dict | None = None, tool: str | None = None) -> str:
    """Arm an action. Refuses unless wake phrase was heard first. Bound to tool name & argument hash."""
    if not wake_heard:
        return "I need the wake phrase first for that one — no destructive orders without it."
    tool_name = tool or action
    arg_h = tools.hash_args(args or {})
    PENDING.update(
        action=action,
        tool=tool_name,
        arg_hash=arg_h,
        description=description,
        args=args or {},
        expires=time.time() + config.TOOL_CONFIRM_TIMEOUT,
        wake_heard=True,
    )
    return f"Okay — this will {description}. Say yes within fifteen seconds to confirm, or cancel."


def _run_confirmed(action: str) -> str:
    saved_args = dict(PENDING.get("args") or {})
    PENDING.update(action=None, tool=None, arg_hash=None, description=None, args={}, expires=0.0, wake_heard=False)
    if action == "shutdown":
        subprocess.Popen(["shutdown", "/s", "/t", "60"], shell=False)
        return "Initiating shutdown in sixty seconds. Say 'abort shutdown' to cancel."
    if action == "restart":
        subprocess.Popen(["shutdown", "/r", "/t", "60"], shell=False)
        return "Initiating restart in sixty seconds."
    if action == "lock":
        subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"], shell=False)
        return "Locking your workstation now."
    if action == "close_chrome_tab":
        mode = saved_args.get("mode", "close_current_tab")
        payload: dict[str, object] = {"action": mode, "confirmed": True}
        if saved_args.get("tab_query"):
            payload["tab_query"] = saved_args["tab_query"]
        res = tools.execute_tool("chrome_tab_control", payload)
        if res.get("error"):
            return res["error"]
        if res.get("status") == "closed_tab":
            return f"Closed {res.get('tab_title', 'that tab')} in Chrome."
        return res.get("message") or "Done."
    if action == "close_app":
        target = saved_args.get("app_name", "")
        payload: dict[str, object] = {"app_name": target, "confirmed": True}
        if saved_args.get("exclude_apps"):
            payload["exclude_apps"] = saved_args["exclude_apps"]
        res = tools.execute_tool("close_app", payload)
        if res.get("error"):
            return res["error"]
        if res.get("status") == "closed":
            closed_list = res.get("closed_windows") or []
            if target == "all" and closed_list:
                return f"Closed {len(closed_list)} open window(s)."
            return f"Closed {target}."
        return res.get("message") or f"Could not find {target} running."
    if action == "confirmed_replay":
        replay = saved_args.get("utterance", "")
        if replay:
            out = handle_command(replay, wake_heard=True)
            if out:
                return out
        return "Nothing ran."
    if action == "clear_memory":
        save_memory([])
        return "Cleared your remembered notes."
    if action == "job_eval":
        target_url = saved_args.get("url")
        if not target_url:
            return "No job link found to evaluate."
        from job_assistant import runner
        try:
            res = runner.process_job_link_j1(target_url, headless=False)
            return res.get("spoken_summary") or res.get("message") or "Finished checking that job page."
        except Exception as e:
            return f"Couldn't read that job page: {e}"
    return "Nothing to confirm."


_CAPABILITY_PHRASES = {
    "get_current_datetime": "check the date and time",
    "get_disk_space": "check disk space",
    "get_folder_size": "measure folder sizes",
    "get_biggest_folders": "find large folders",
    "get_system_status": "check battery, CPU, and RAM",
    "list_running_apps": "list running apps",
    "search_files": "find files safely by name",
    "list_open_windows": "check open windows",
    "get_weather": "check weather",
    "web_lookup": "look up quick facts and live news",
    "analyze_website": "analyze public websites and write full build prompts",
    "build_website_project": "build and preview multi-file HTML/CSS/JS websites locally",
    "list_installed_apps": "list all installed apps on your laptop",
    "get_access_policy": "explain which apps and screens are allowed or not allowed",
    "open_app": "open any safe installed app",
    "close_app": "close apps after asking",
    "window_action": "focus or minimize windows",
    "chrome_tab_control": "open, switch, list, or close Chrome tabs",
    "media_volume_control": "adjust speaker volume, percentage, and media playback",
    "take_screenshot": "take screenshots to D drive",
    "set_timer": "set countdown timers and reminders",
    "list_timers": "list active timers",
    "cancel_timer": "cancel timers",
    "analyze_screen": "read non-sensitive errors and pages on screen when asked",
    "clipboard_assistant": "summarize or polish copied clipboard text",
    "run_routine": "run safe workspace routines like coding mode",
    "inspect_window_ui": "inspect interactive controls inside open windows",
    "click_ui_element": "click buttons or items inside non-sensitive apps",
    "type_into_app": "type or search inside apps",
    "whatsapp_action": "send WhatsApp messages or start WhatsApp voice/video calls",
    "send_to_ide_agent": "type and send messages inside Antigravity, Cursor, or VS Code Agent chat",
    "app_hotkey": "send safe keyboard shortcuts",
    "create_folder": "create folders safely on Desktop or in D drive",
    "create_project_file": "create safe project files and briefs",
    "list_directory": "list files inside safe folders",
    "read_project_file": "read safe project files and reports",
    "analyze_project_folder": "summarize project progress reports",
    "open_folder_in_ide": "open project folders in Antigravity, Cursor, or VS Code and brief agents",
    "jarvis_briefing": "deliver a full Jarvis system briefing",
    "system_diagnostics": "run system performance and Wi-Fi diagnostics",
    "save_note": "save quick notes on D drive",
    "list_notes": "read saved quick notes",
}


_SENSITIVE_SECURITY_RE = re.compile(
    r"(?:\b(?:password|passwords|passcode|passphrase|pin\s+number|otp|cvv|credit\s*card|"
    r"bank\s+login|banking\s+password|saved\s+logins?|browser\s+cookies|login\s+data|api\s*key|"
    r"secret\s*key|ssh\s*key|id_rsa|private\s*key|credential\s*manager|regedit|"
    r"registry\s+editor|account\s+security|browsing\s+histor(?:y|ies)|"
    r"search\s+histor(?:y|ies)|browser\s+histor(?:y|ies)|chrome\s+history|visited\s+links|"
    r"bitwarden|1password|lastpass|keepass|incognito|inprivate|"
    r"(?:disable|turn\s+off)\s+(?:windows\s+)?(?:defender|antivirus|firewall|security)|"
    r"bitlocker|profile\.json)\b|(?:^|\s)\.env(?:\.[a-z0-9_-]+)?(?=\s|$))",
    re.IGNORECASE,
)

_DESTRUCTIVE_FILE_FORMAT_RE = re.compile(
    r"\b(?:format\s+(?:my\s+|the\s+|this\s+)?(?:drive|disk|partition|system|pc|computer|[a-z]:)|diskpart|"
    r"wipe\s+(?:my\s+|the\s+|this\s+)?(?:drive|disk|pc|computer|folder|files?)|factory\s+reset|"
    r"reset\s+(?:my\s+|the\s+|this\s+)?(?:pc|computer|windows)|"
    r"(?:delete|erase|remove|shred)\s+(?:all\s+|my\s+|the\s+)?(?:file|files|folder|directory|desktop|documents|downloads|everything)|"
    r"empty\s+(?:the\s+)?recycle\s+bin)\b",
    re.IGNORECASE,
)

_SECRET_MEMORY_RE = re.compile(
    r"\b(?:password|passcode|passphrase|pin|otp|cvv|api\s*key|secret|token|"
    r"credit\s*card|debit\s*card|bank\s*account|aadhaar|ssn|pan\s*number)\b",
    re.IGNORECASE,
)

_DANGLING_TAIL_WORDS = {
    "a", "an", "the", "and", "or", "but", "to", "for", "of", "in", "on", "at",
    "with", "from", "by", "my", "your", "this", "that", "these", "those",
    "open", "close", "search", "find", "check", "play", "please", "tab", "uh", "um",
}

_AMBIGUOUS_BARE_FRAGMENTS = {
    "open", "close", "switch", "tab", "tabs", "chrome", "delete", "remove",
    "format", "turn off", "shut", "open the", "close the", "close it",
}

_FUZZY_COMMAND_CANDIDATES = (
    "what is my battery",
    "what time is it",
    "what day is it",
    "open chrome",
    "open notepad",
    "open spotify",
    "open calculator",
    "close chrome tab",
    "volume up",
    "volume down",
    "mute volume",
    "take a screenshot",
    "what windows are open",
    "what do you remember",
)


def _looks_incomplete_utterance(text: str) -> bool:
    """Detect mid-sentence speech pauses so Alfred waits cleanly instead of cutting off."""
    words = text.strip().lower().split()
    if not words:
        return False
    return words[-1].strip(".,!?;:") in _DANGLING_TAIL_WORDS and len(words) <= 8


def _is_sensitive_secret(text: str) -> bool:
    return intelligence.is_sensitive_fact(text) or bool(_SECRET_MEMORY_RE.search(text or ""))


def _request_reversible_confirm(action: str, description: str, args: dict | None = None) -> str:
    """Confirmation gate for reversible/ambiguous actions ('Did you mean ...?')."""
    return _request_confirm(action, description, wake_heard=True, args=args, tool=action)


def format_capabilities() -> str:
    """Generate a voice-friendly summary of actual capabilities directly from the tool registry."""
    if not config.TOOLS_ENABLED:
        return (
            "Right now laptop control tools are disabled. "
            "I can answer general questions, open a Google search in your browser, or open basic apps."
        )

    tool_caps = []
    for name in tools.REGISTRY:
        phrase = _CAPABILITY_PHRASES.get(name, name.replace("_", " "))
        if phrase not in tool_caps:
            tool_caps.append(phrase)

    if tool_caps:
        if len(tool_caps) > 1:
            tools_clause = f"On your laptop, I can {', '.join(tool_caps[:-1])}, and {tool_caps[-1]}."
        else:
            tools_clause = f"On your laptop, I can {tool_caps[0]}."
    else:
        tools_clause = "I don't have any laptop control tools enabled right now."

    return (
        f"I can answer questions, open a Google search in your browser, and open basic apps. "
        f"{tools_clause} "
        f"Destructive commands like shutdown are disabled."
    )


def handle_command(text: str, wake_heard: bool = False) -> str | None:
    """Execute built-in commands. Returns a spoken reply, or None to fall through to AI.

    wake_heard: True only when the utterance arrived inside a wake-phrase session.
    """
    p = text.strip().lower()
    LAST_MATCH.update(rule=None, url=None)

    # --- confirmation gate for actions requiring confirmation ---
    if PENDING["action"]:
        if time.time() > PENDING["expires"]:
            PENDING.update(action=None, tool=None, arg_hash=None, description=None, expires=0.0, wake_heard=False)
        elif not PENDING["wake_heard"]:
            PENDING.update(action=None, tool=None, arg_hash=None, description=None, expires=0.0, wake_heard=False)
            return "Ignoring that — I didn't hear the wake phrase for the request."
        elif any(w in p for w in CANCEL_WORDS):
            PENDING.update(action=None, tool=None, arg_hash=None, description=None, expires=0.0, wake_heard=False)
            return "Cancelled."
        elif (
            p in CONFIRM_WORDS
            or any(p == w for w in CONFIRM_WORDS)
            or p in ("confirm yes", "yes please", "yes do it")
        ):
            return _run_confirmed(PENDING["action"])
        elif any(p.startswith(w + " ") for w in ("yes", "yeah", "confirm", "sure", "ok", "okay")):
            # If user clarified exclusions ("yes close all apps except ..."), execute updated scope cleanly
            if PENDING["action"] == "close_app" and ("except " in p or "exclude" in p or "but keep" in p):
                PENDING.update(action=None, tool=None, arg_hash=None, description=None, expires=0.0, wake_heard=False)
            else:
                return _run_confirmed(PENDING["action"])
        else:
            PENDING.update(action=None, tool=None, arg_hash=None, description=None, expires=0.0, wake_heard=False)
            return "Cancelled."

    if not p:
        return "Yeah?"

    # --- Strict hard guardrails: personal credentials, account security, delete & format ---
    if _SENSITIVE_SECURITY_RE.search(p) and not p.startswith("remember "):
        _rule("blocked_sensitive")
        return "Not allowed to inspect."

    if _DESTRUCTIVE_FILE_FORMAT_RE.search(p):
        _rule("blocked_destructive_file")
        return "I never delete files, empty the recycle bin, format drives, or wipe folders."

    if p in _AMBIGUOUS_BARE_FRAGMENTS:
        _rule("ambiguous_fragment")
        return "Did you mean a specific app or Chrome tab? Tell me the full command, like open Chrome or close the YouTube tab."

    if re.search(r"\b(?:(?:what|which)\s+(?:apps?|applications?|screens?|windows?|things?)\s+(?:are|is)\s+(?:allowed|not\s+allowed|blocked|permitted)|(?:what\s+(?:are\s+you|is\s+alfred)\s+)?allowed\s+(?:and\s+not\s+allowed\s+)?to\s+(?:inspect|access|open)|what\s+can\s+you\s+inspect|which\s+apps\s+can\s+you\s+(?:access|open|control)|(?:list|show|what\s+are)\s+(?:all\s+|my\s+)?installed\s+apps)\b", p):
        _rule("access_policy")
        policy = tools.execute_tool("get_access_policy", {})
        if policy.get("error"):
            return policy["error"]
        count = policy.get("allowed_installed_app_count", 0)
        examples = ", ".join((policy.get("allowed_app_examples") or [])[:10])
        blocked_found = ", ".join((policy.get("not_allowed_installed_found") or [])[:5])
        if "installed apps" in p:
            apps_res = tools.execute_tool("list_installed_apps", {})
            listed = ", ".join((apps_res.get("apps") or [])[:15])
            return (
                f"Allowed: {count} installed apps including {listed}. "
                f"Not allowed: password managers, saved passwords/OTPs, .env/keys, browser history, private/banking screens, registry/defender tools, file deletion, or shutdown."
            )
        blocked_part = f" (on this laptop: {blocked_found})" if blocked_found else ""
        return (
            f"Allowed to access and inspect: {count} safe installed laptop apps (such as {examples}), "
            f"active non-sensitive screens/pages, Chrome tabs, non-secret clipboard text, and workspace folders on Desktop and D drive. "
            f"Not allowed to inspect{blocked_part}: password managers, saved passwords/PINs/OTPs/keys, .env files, browser logins/cookies/search history, "
            f"incognito or banking screens, Windows Registry/Defender/Firewall tools, file deletion, drive formatting, or shutdown."
        )

    if re.search(r"\b(what can you do|what are your capabilities|what are you capable of|what tools (do you have|can you run)|list your tools)\b", p):
        _rule("capabilities")
        return format_capabilities()

    # Job link evaluation (Phase J1)
    m_job = re.search(r"\b(?:check|evaluate|read|analyze)?\s*job\s+(?:link|posting|url)?\s*(?P<url>[a-zA-Z0-9+.-]+:[^\s]+)", p, re.IGNORECASE)
    if not m_job and ("://" in p or p.startswith("http")):
        if any(portal in p for portal in ("greenhouse", "lever", "workday", "ashby", "naukri", "linkedin", "forms.gle", "docs.google.com/forms", "jobs", "careers")):
            m_job = re.search(r"(?P<url>[a-zA-Z0-9+.-]+:[^\s]+)", p)

    if m_job:
        raw_url = m_job.group("url").rstrip(".,!?;:")
        from job_assistant.url_safety import validate_job_url, UnsafeURLError
        try:
            norm_url, hostname = validate_job_url(raw_url)
        except UnsafeURLError as exc:
            _rule("job_eval_unsafe")
            return f"I can't open that URL: {exc}"

        _rule("job_eval_request")
        return _request_confirm(
            action="job_eval",
            description=f"open the job link from {hostname} in your browser",
            wake_heard=wake_heard,
            args={"url": norm_url, "hostname": hostname},
            tool="job_eval",
        )

    if re.search(r"\b(what|current) time\b|\btime is it\b", p):
        _rule("time")
        t = datetime.now().strftime("%I:%M %p").lstrip("0")
        return f"The time is {t}."

    if re.search(r"\b(what|current) date\b|\bwhat day is\b", p):
        _rule("date")
        return f"Today is {datetime.now().strftime('%A, %B %d')}."

    if re.search(r"open (notepad|calculator|paint|explorer|file explorer|cmd|terminal)\b", p):
        apps = {
            "notepad": ["notepad.exe"],
            "paint": ["mspaint.exe"],
            "explorer": ["explorer.exe"],
            "file explorer": ["explorer.exe"],
            "cmd": ["cmd.exe"],
            "terminal": ["wt.exe"],
            "calculator": ["calc.exe"],
        }
        target = next((a for a in apps if a in p), None)
        if target:
            _rule("open_app")
            cmd = apps[target]
            try:
                subprocess.Popen(cmd, shell=False)
                return f"Opening {target.replace('file explorer', 'File Explorer')}."
            except Exception:
                return f"Couldn't open {target}."
        return None

    m_open_ext = re.match(
        r"^(?:(?:please|can\s+you|could\s+you|would\s+you|kindly|hey|alfred|alfie|alfredo)\b[,\s]+)*(?:open|launch|start)\s+(?P<raw>.+?)$",
        p,
    )
    if m_open_ext:
        raw_target = m_open_ext.group("raw").strip()
        is_web_phrase = bool(re.search(r"\b(?:website|web\s*site|site|webpage|web\s*page|tab)\b", raw_target))
        if not is_web_phrase and "." not in raw_target:
            explicit_app = bool(re.search(r"\b(?:app|application|program|software)\s*$", raw_target))
            app_q = re.sub(r"^(?:the|my)\s+", "", raw_target).strip()
            app_q = re.sub(r"\s+(?:app|application|program|software)$", "", app_q).strip()
            app_q = app_q.replace("vs code", "vscode").strip()
            if app_q in {"display settings", "sound settings", "wifi settings", "bluetooth settings"}:
                app_q = app_q.replace(" settings", "").strip()
            if app_q and app_q != "google":
                if (
                    explicit_app
                    or tools._is_blocked_app_target(app_q)
                    or app_q in tools._APP_EXECUTABLES
                    or app_q in tools._SAFE_SETTINGS_URIS
                    or tools.has_installed_app(app_q)
                ):
                    _rule("open_app_tool")
                    HUD.set_status("working", f"Opening {app_q}...")
                    res = tools.execute_tool("open_app", {"app_name": app_q})
                    if res.get("blocked_inspect"):
                        return "Not allowed to inspect."
                    if res.get("error"):
                        return res["error"]
                    return f"Opening {res.get('app', app_q)}."

    m_tab_close = re.match(
        r"^" + _FILLER + r"close\s+(?:the\s+|this\s+)?(?:(?P<query>.+?)\s+)?tab(?:\s+(?:in|inside|on)\s+(?:google\s+)?chrome)?$",
        p,
    ) or re.match(
        r"^" + _FILLER + r"close\s+(?:google\s+)?chrome\s+tab(?:\s+(?P<query2>.+))?$",
        p,
    )
    if m_tab_close:
        _rule("close_chrome_tab_confirm")
        q = (m_tab_close.groupdict().get("query") or m_tab_close.groupdict().get("query2") or "").strip()
        q = re.sub(r"^(?:current|active|this)\s*$", "", q).strip()
        if q:
            return _request_reversible_confirm(
                "close_chrome_tab",
                f"close the '{q}' tab in Google Chrome",
                args={"mode": "close_tab", "tab_query": q},
            )
        return _request_reversible_confirm(
            "close_chrome_tab",
            "close the active tab in Google Chrome",
            args={"mode": "close_current_tab"},
        )

    m_tab_nav = re.match(
        r"^" + _FILLER + r"(?P<cmd>new\s+tab|next\s+tab|previous\s+tab|reopen\s+(?:closed\s+)?tab)(?:\s+(?:in|on)\s+(?:google\s+)?chrome)?$",
        p,
    )
    if m_tab_nav:
        _rule("chrome_tab_nav")
        cmd_str = m_tab_nav.group("cmd")
        act = (
            "new_tab" if "new" in cmd_str
            else "next_tab" if "next" in cmd_str
            else "prev_tab" if "previous" in cmd_str
            else "reopen_tab"
        )
        res = tools.execute_tool("chrome_tab_control", {"action": act})
        return res.get("error") or res.get("message") or f"Done ({act.replace('_', ' ')})."

    m_close_all = re.match(
        r"^" + _FILLER + r"(?:yes\s+)?close\s+(?:every|all)\s+(?:open\s+)?(?:app|apps|application|applications|window|windows)(?:\s+(?:except|exclude|excluding|but\s+keep)\s+(?P<excl>.+))?$",
        p,
    )
    if m_close_all:
        _rule("close_all_confirm")
        raw_excl = (m_close_all.group("excl") or "").strip()
        excl_list = [
            re.sub(r"^(?:the|my)\s+|\s+(?:app|application)$", "", item.strip()).strip()
            for item in re.split(r"\s*(?:,|and)\s+", raw_excl)
            if item.strip()
        ] if raw_excl else []
        if p.startswith("yes "):
            r = tools.execute_tool("close_app", {"app_name": "all", "confirmed": True, "exclude_apps": excl_list})
            if r.get("error"):
                return r["error"]
            if r.get("status") == "closed":
                return f"Closed {len(r.get('closed_windows') or [])} window(s)."
            return r.get("message") or "No matching windows found."
        desc = "close all open apps" + (f" except {', '.join(excl_list)}" if excl_list else "")
        return _request_reversible_confirm("close_app", desc, args={"app_name": "all", "exclude_apps": excl_list})

    m_close_app = re.match(r"^" + _FILLER + r"close\s+(?:the\s+)?(?P<app>[a-z0-9 ._+-]+)$", p)
    if m_close_app and not re.search(r"\b(?:and|then)\b", m_close_app.group("app")):
        target_app = re.sub(r"\s+(?:app|application|window)$", "", m_close_app.group("app").strip()).strip()
        if target_app in tools.PROTECTED_PROCESS_NAMES or any(
            x.rstrip(".exe") == target_app for x in tools.PROTECTED_PROCESS_NAMES
        ):
            _rule("blocked_protected_app")
            return f"I cannot close critical Windows system component {target_app}."
        _rule("close_app_confirm")
        return _request_reversible_confirm(
            "close_app",
            f"close {target_app}",
            args={"app_name": target_app},
        )

    m_vol_pct = re.match(r"^" + _FILLER + r"(?:set\s+)?(?:the\s+)?volume\s+(?:to\s+)?(?P<pct>\d{1,3})\s*(?:%|percent)?$", p)
    if m_vol_pct:
        _rule("set_volume")
        pct = max(0, min(100, int(m_vol_pct.group("pct"))))
        res = tools.execute_tool("media_volume_control", {"action": "set_volume", "level_percent": pct})
        return res.get("error") or f"Set volume to {pct} percent."

    if re.match(r"^" + _FILLER + r"(?:increase|raise|turn\s+up)\s+(?:the\s+)?volume|volume\s+up$", p):
        _rule("volume_up")
        res = tools.execute_tool("media_volume_control", {"action": "volume_up", "steps": 3})
        return res.get("error") or "Turned the volume up."
    if re.match(r"^" + _FILLER + r"(?:decrease|lower|turn\s+down)\s+(?:the\s+)?volume|volume\s+down$", p):
        _rule("volume_down")
        res = tools.execute_tool("media_volume_control", {"action": "volume_down", "steps": 3})
        return res.get("error") or "Turned the volume down."
    if re.match(r"^" + _FILLER + r"(?:mute|unmute)(?:\s+(?:the\s+)?(?:volume|sound|audio))?$", p):
        _rule("mute_toggle")
        res = tools.execute_tool("media_volume_control", {"action": "mute"})
        return res.get("error") or "Toggled mute."
    if re.match(r"^" + _FILLER + r"(?:pause|resume)(?:\s+(?:the\s+)?(?:music|song|media|playback))?$", p):
        _rule("media_play_pause")
        res = tools.execute_tool("media_volume_control", {"action": "play_pause"})
        return res.get("error") or "Toggled media playback."
    if re.match(r"^" + _FILLER + r"next\s+(?:song|track)$", p):
        _rule("media_next")
        res = tools.execute_tool("media_volume_control", {"action": "next_track"})
        return res.get("error") or "Skipped to the next track."
    if re.match(r"^" + _FILLER + r"previous\s+(?:song|track)$", p):
        _rule("media_prev")
        res = tools.execute_tool("media_volume_control", {"action": "prev_track"})
        return res.get("error") or "Went to the previous track."

    if re.match(r"^" + _FILLER + r"(?:minimize\s+all\s+windows|show\s+desktop)$", p):
        _rule("show_desktop")
        res = tools.execute_tool("window_action", {"action": "show_desktop"})
        return res.get("error") or "Minimized all windows."

    if re.match(r"^" + _FILLER + r"(?:take\s+a\s+)?screenshot$", p):
        _rule("screenshot")
        res = tools.execute_tool("take_screenshot", {})
        if res.get("error"):
            return res["error"]
        return f"Saved screenshot to {res.get('path')}."

    if re.match(r"^" + _FILLER + r"(?:what\s+windows\s+are\s+open|list\s+open\s+windows)$", p):
        _rule("list_windows")
        res = tools.execute_tool("list_open_windows", {})
        if res.get("error"):
            return res["error"]
        wins = res.get("windows") or []
        return "Open windows: " + ", ".join(wins[:5]) if wins else "No open windows found."

    if re.match(r"^" + _FILLER + r"(?:stop\s+(?:speaking|talking)|be\s+quiet|quiet|silence)$", p):
        _rule("stop_speaking")
        tts.stop_speaking()
        return "Stopped."

    if re.match(r"^" + _FILLER + r"(?:list|what\s+are|show)\s+(?:my\s+)?(?:open\s+)?chrome\s+tabs$|^" + _FILLER + r"what\s+tabs\s+are\s+open(?:\s+in\s+chrome)?$", p):
        _rule("list_chrome_tabs")
        res = tools.execute_tool("chrome_tab_control", {"action": "list_tabs"})
        if res.get("error"):
            return res["error"]
        tabs = res.get("tabs") or []
        if not tabs:
            return res.get("message") or "No Chrome tabs found."
        return "Open Chrome tabs: " + ", ".join(tabs[:6])

    m_timer = re.match(
        r"^" + _FILLER + r"(?:set\s+(?:a\s+)?(?:(?P<pre>\d+\s*(?:hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s)\b(?:\s*(?:,?\s*and\s+|,\s*|\s+)\d+\s*(?:hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s)\b)*)\s+)?timer(?:\s+(?:for\s+)?(?P<post>.+))?|remind\s+me\s+(?:in\s+)?(?P<rem>.+))$",
        p,
    )
    if m_timer:
        _rule("set_timer")
        pre = (m_timer.group("pre") or "").strip()
        post = (m_timer.group("post") or "").strip()
        rem = (m_timer.group("rem") or "").strip()
        if pre:
            dur = pre
            lbl = re.sub(r"^(?:called|named|for|to)\s+", "", post, flags=re.IGNORECASE).strip() or "Timer"
        else:
            dur, lbl = jarvis_features.parse_duration_and_label(rem or post)
        if not dur:
            return "Tell me how long the timer should be, for example five minutes."
        res = tools.execute_tool("set_timer", {"duration_text": dur, "label": lbl})
        if res.get("error"):
            return res["error"]
        return f"Timer set for {dur} ({res.get('label', 'Timer')})."

    if re.match(r"^" + _FILLER + r"(?:list|check|what\s+are\s+my)\s+timers$", p):
        _rule("list_timers")
        res = tools.execute_tool("list_timers", {})
        items = res.get("timers") or []
        if not items:
            return "You have no active timers."
        summary = ", ".join(f"{t['label']} ({t['remaining_seconds']}s left)" for t in items[:4])
        return f"Active timers: {summary}."

    m_ctimer = re.match(r"^" + _FILLER + r"cancel\s+(?:the\s+)?(?:(?P<q>.+?)\s+)?timers?$", p)
    if m_ctimer:
        _rule("cancel_timer")
        q = (m_ctimer.group("q") or "").strip() or None
        res = tools.execute_tool("cancel_timer", {"query": q} if q else {})
        cnt = res.get("cancelled_count", 0)
        return f"Cancelled {cnt} timer(s)." if cnt else "No matching timer was active."

    if re.match(r"^" + _FILLER + r"(?:(?:look\s+at|check|read|view|see|analyze|explain)\s+(?:what(?:'s|\s+is)\s+on\s+)?(?:my|the|this)\s+(?:screen|page)(?:\s+and\s+.+)?|can\s+you\s+see\s+(?:my|the|this)\s+(?:screen|page).*|what(?:'s|\s+is)\s+(?:this\s+error|on\s+(?:my|the|this)\s+(?:screen|page)).*)$", p):
        _rule("analyze_screen")
        HUD.set_status("working", "Checking screen...")
        res = tools.execute_tool("analyze_screen", {"question": text})
        if res.get("blocked_inspect"):
            return "Not allowed to inspect."
        if res.get("error"):
            return res["error"]
        return res.get("analysis") or "I checked the screen, but saw nothing clear to report."

    m_clip = re.match(
        r"^" + _FILLER + r"(?P<act>summarize|explain|read|fix(?:\s+grammar\s+(?:of|in))?)\s+(?:what\s+i\s+copied|my\s+clipboard|the\s+clipboard)$",
        p,
    ) or re.match(r"^" + _FILLER + r"what\s+did\s+i\s+copy$", p)
    if m_clip:
        _rule("clipboard_assistant")
        act_raw = (m_clip.groupdict().get("act") or "read").lower()
        act = (
            "summarize" if "summarize" in act_raw
            else "fix_grammar" if "fix" in act_raw
            else "explain" if "explain" in act_raw
            else "read"
        )
        res = tools.execute_tool("clipboard_assistant", {"action": act})
        if res.get("blocked_inspect"):
            return "Not allowed to inspect."
        return res.get("error") or res.get("result") or res.get("text") or "Done."

    if re.match(r"^" + _FILLER + r"(?:give\s+me\s+(?:a\s+)?|full\s+|morning\s+|status\s+|jarvis\s+)?briefing$", p):
        _rule("jarvis_briefing")
        HUD.set_status("working", "Preparing Jarvis briefing...")
        city = None
        for m in load_memory():
            fact = str(m.get("fact") or "")
            m_city = re.match(r"^(?:i\s+live\s+in|i\s+am\s+from|my\s+city\s+is)\s+(.+)$", fact, re.IGNORECASE)
            if m_city:
                city = m_city.group(1).strip(" .")
        b = tools.execute_tool("jarvis_briefing", {"city": city} if city else {})
        if b.get("error"):
            return b["error"]
        batt = b.get("battery") or {}
        ram = b.get("ram") or {}
        net = b.get("network") or {}
        disks = b.get("disks") or {}
        d_parts = [f"{drv} drive {info['free_gb']} gigabytes free" for drv, info in disks.items()]
        net_str = f"online at {net.get('local_ip')}" if net.get("online") else "offline"
        batt_str = f"battery {batt.get('percent')} percent" if batt.get("percent") is not None else "desktop power"
        if batt.get("power_plugged"):
            batt_str += " charging"
        timers_n = len(b.get("active_timers") or [])
        wx = b.get("weather") or {}
        wx_str = f" Weather in {wx.get('city')}: {wx.get('temperature_c')} degrees and {wx.get('condition')}." if wx.get("temperature_c") is not None else ""
        return (
            f"Today is {b.get('weekday')}, {str(b.get('time', ''))[:16].replace('T', ' ')}. "
            f"System {net_str}, {batt_str}, CPU {b.get('cpu_percent')} percent, RAM {ram.get('percent')} percent"
            f"{(', ' + ', '.join(d_parts)) if d_parts else ''}. "
            f"You have {timers_n} active timer(s) and {b.get('note_count', 0)} saved note(s).{wx_str}"
        )

    if re.match(r"^" + _FILLER + r"(?:system\s+diagnostics|diagnose\s+(?:my\s+)?(?:system|laptop|pc)|why\s+is\s+my\s+laptop\s+slow|check\s+(?:my\s+)?(?:wifi|wi-fi|internet|network)|what(?:'s|\s+is)\s+my\s+(?:lan\s+|local\s+)?ip)$", p):
        _rule("system_diagnostics")
        HUD.set_status("working", "Running system diagnostics...")
        d = tools.execute_tool("system_diagnostics", {})
        if d.get("error"):
            return d["error"]
        net = d.get("network") or {}
        ram = d.get("ram") or {}
        warns = d.get("warnings") or []
        top_apps = ", ".join(a.get("name", "") for a in (d.get("top_memory_apps") or [])[:3] if a.get("name"))
        warn_str = " Warnings: " + "; ".join(warns) + "." if warns else " No system warnings."
        return (
            f"Internet is {'online' if net.get('online') else 'offline'} with local IP {net.get('local_ip')}. "
            f"CPU is at {d.get('cpu_percent')} percent and RAM at {ram.get('percent')} percent"
            f"{(', top memory apps: ' + top_apps) if top_apps else ''}.{warn_str}"
        )

    m_note = re.match(r"^" + _FILLER + r"(?:take\s+a\s+note|save\s+(?:a\s+)?note|add\s+(?:a\s+)?note|note\s+that)[:\s]+(?P<txt>.+)$", p)
    if m_note:
        _rule("save_note")
        raw_note = text[len(text) - len(m_note.group("txt")):].strip() if len(text) >= len(m_note.group("txt")) else m_note.group("txt").strip()
        res = tools.execute_tool("save_note", {"note": raw_note})
        if res.get("blocked_inspect"):
            return "Not allowed to inspect."
        return res.get("error") or f"Saved note to D drive: {res.get('note', '')}"

    if re.match(r"^" + _FILLER + r"(?:read|list|show|what\s+are)\s+(?:my\s+)?notes$", p):
        _rule("list_notes")
        res = tools.execute_tool("list_notes", {"limit": 6})
        if res.get("error"):
            return res["error"]
        items = res.get("notes") or []
        if not items:
            return "You don't have any saved notes yet."
        return "Your recent notes: " + "; ".join(items)

    m_routine = re.match(
        r"^" + _FILLER + r"(?:start\s+|activate\s+|run\s+)?(?P<rname>coding\s+(?:mode|setup)|study\s+(?:mode|setup)|chill\s+(?:mode|setup))$",
        p,
    )
    if m_routine:
        _rule("run_routine")
        rname = m_routine.group("rname").replace("setup", "mode").strip()
        res = tools.execute_tool("run_routine", {"name": rname})
        if res.get("error"):
            return res["error"]
        return f"Started {rname}."

    m_mkdir = re.match(
        r"^" + _FILLER + r"(?:create|make)\s+(?:a\s+)?(?:new\s+)?folder\s+(?:in|on)\s+(?P<base>desktop|documents|downloads)\s+(?:and\s+)?(?:named|called|name\s+it(?:\s+by)?)\s+(?P<name>[a-z0-9 _-]+)$",
        p,
    )
    if m_mkdir:
        _rule("create_folder")
        target = f"{m_mkdir.group('base')}/{m_mkdir.group('name').strip()}"
        res = tools.execute_tool("create_folder", {"folder_path": target})
        return res.get("error") or f"Created folder {res.get('path', target)}."

    m_click = re.match(
        r"^" + _FILLER + r"(?:click|press|tap)\s+(?:the\s+)?(?P<el>[a-z0-9 ._+-]+?)(?:\s+(?:button|icon|tab|profile|bar))?(?:\s+(?:in|on)\s+(?P<win>[a-z0-9 ._+-]+))?$",
        p,
    )
    if m_click and not any(w in m_click.group("el") for w in ("and ", "then ")):
        _rule("click_ui_element")
        args = {"element_name": m_click.group("el").strip()}
        if m_click.group("win"):
            args["window_query"] = m_click.group("win").strip()
        res = tools.execute_tool("click_ui_element", args)
        if res.get("blocked_inspect"):
            return "Not allowed to inspect."
        return res.get("error") or f"Clicked {res.get('element', args['element_name'])} in {res.get('window', 'the active window')}."


    if _OPEN_GOOGLE.match(p):
        _web("open_google", "https://www.google.com")
        return "Opening Google."

    m = _WEB_SEARCH.match(p)
    if m:
        query = (m.group("search") or m.group("google") or m.group("look") or "")
        query = query.strip(" .?!,")
        if query:
            url = f"https://www.google.com/search?q={requests.utils.quote(query)}"
            _web("web_search", url)
            return f"Searching for {query}."
        return "What should I search for?"

    m = _WEB_SITE.match(p)
    if m:
        if m.group("domain"):
            site, rule = m.group("domain"), "open_domain"
        else:
            site = (m.group("named") or m.group("bare") or "").strip()
            rule = "open_website" if m.group("named") else "open_site_name"
            site = re.sub(r"\b(please|alfred|alfie|alfredo)\b", "", site).strip(" .,")
            if "." not in site:
                site += ".com"
        if site:
            _web(rule, f"https://{site}")
            return f"Opening {site}."
        return None

    m = _YOUTUBE.match(p)
    if m:
        query = m.group("query").strip(" .?!,")
        if query:
            url = f"https://www.youtube.com/results?search_query={requests.utils.quote(query)}"
            _web("youtube", url)
            return f"Pulling up {query} on YouTube."
        return "What should I play?"

    if "joke" in p:
        _rule("joke")
        try:
            data = requests.get("https://official-joke-api.appspot.com/random_joke", timeout=5).json()
            return f"{data['setup']} ... {data['punchline']}"
        except Exception:
            return "I had an Avengers joke ready, but they might assemble."

    _RECALL_QUESTION_RE = re.compile(
        r"^(?:do\s+you\s+|did\s+you\s+|can\s+you\s+|could\s+you\s+|have\s+you\s+|what\s+do\s+you\s+|what\s+did\s+i\s+)"
        r"(?:remember|recall|know)\b|what\s+did\s+i\s+tell\s+you|do\s+you\s+know\s+my\b",
        re.IGNORECASE,
    )
    if _RECALL_QUESTION_RE.search(p) or "what do you remember" in p or "what did i tell you" in p or "remember my" in p and p.startswith(("do ", "did ", "can ", "could ", "what ", "i asked ")):
        _rule("recall")
        memory = load_memory()
        if not memory:
            return "You haven't told me anything to remember yet."
        if "name" in p:
            for item in reversed(memory):
                f = str(item.get("fact") or "")
                m_n = re.match(r"^(?:my\s+name\s+is|call\s+me)\s+(.+)$", f, re.IGNORECASE)
                if m_n:
                    return f"Your name is {m_n.group(1).strip(' .')}."
            return "I don't have your name saved yet. Tell me your name and I'll remember it."
        latest = "; ".join(m["fact"] for m in memory[-6:])
        return f"You told me: {latest}."

    _INTERROGATIVE_RE = re.compile(
        r"^(?:do|did|can|could|would|will|what|who|where|when|why|how|have|has|are|is|i\s+asked)\b",
        re.IGNORECASE,
    )
    if (
        (p.startswith("remember ") or " remember " in p)
        and not p.endswith("?")
        and not _INTERROGATIVE_RE.match(p)
        and " or not" not in p
        and " or now" not in p
    ):
        _rule("remember")
        fact = p.split("remember", 1)[1].strip(" .")
        fact = re.sub(r"^that\s+", "", fact).strip(" .")
        if _is_sensitive_secret(fact):
            return "I never store passwords, PINs, OTPs, or sensitive account secrets."
        if len(fact) < 3:
            return "What would you like me to remember?"
        memory = load_memory()
        tier = intelligence.classify_memory_tier("general", fact)
        matched_item, kind = intelligence.find_duplicate_or_conflict(
            memory, fact, text_key="fact", id_key="fact"
        )
        if kind == "conflict" and matched_item is not None:
            for item in memory:
                if item.get("fact") == matched_item:
                    item["fact"] = fact
                    item["category"] = tier
                    item["time"] = datetime.now().isoformat()
                    break
            save_memory(memory)
        elif kind is None:
            memory.append({"fact": fact, "category": tier, "time": datetime.now().isoformat()})
            save_memory(memory)
        return f"Got it — {fact}."

    m_intro = re.match(
        r"^" + _FILLER + r"(?:my\s+name\s+is|call\s+me|i\s+live\s+in|i\s+am\s+from|my\s+favorite\s+[a-z]+\s+is)\s+(?P<val>.+)$",
        p,
    )
    if m_intro and not p.endswith("?"):
        _rule("remember_auto")
        if _is_sensitive_secret(p):
            return "I never store passwords or sensitive secrets."
        memory = load_memory()
        clean_fact = re.sub(r"^" + _FILLER, "", p).strip(" .")
        if clean_fact:
            matched_item, kind = intelligence.find_duplicate_or_conflict(
                memory, clean_fact, text_key="fact", id_key="fact"
            )
            if kind == "conflict" and matched_item is not None:
                for item in memory:
                    if item.get("fact") == matched_item:
                        item["fact"] = clean_fact
                        item["category"] = "personal"
                        item["time"] = datetime.now().isoformat()
                        break
                save_memory(memory)
            elif kind is None:
                memory.append({"fact": clean_fact, "category": "personal", "time": datetime.now().isoformat()})
                save_memory(memory)
        return f"Got it, I'll remember that: {clean_fact}."

    if p.startswith("forget "):
        _rule("forget_memory")
        target = p[len("forget "):].replace("that ", "", 1).strip(" .")
        if target in ("everything", "all memories", "all"):
            return _request_reversible_confirm("clear_memory", "clear all your remembered notes")
        memory = load_memory()
        kept = [m for m in memory if target not in m.get("fact", "").lower()]
        if len(kept) < len(memory):
            save_memory(kept)
            return f"Forgot notes mentioning {target}."
        return f"I didn't find anything remembered about {target}."

    if "battery" in p:
        _rule("battery")
        try:
            import psutil
            batt = psutil.sensors_battery()
            if batt is not None:
                plug = " and charging" if batt.power_plugged else ""
                return f"Battery is at {batt.percent} percent{plug}."
            return "I can't read the battery status on this machine."
        except Exception:
            return "I can't read the battery status on this machine."

    if re.search(r"\b(shutdown|shut down|power off|restart|reboot)\b", p) or (
        "lock" in p and "computer" in p
    ) or "abort shutdown" in p:
        _rule("destructive")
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
            "That is disabled. I do not power down, "
            "restart, or lock this machine on a voice command."
        )


    if re.search(
        r"\b(bye|goodbye|good night|see you|farewell|disappear|go to sleep|sleep mode|sleeping mode|close yourself|close your application|shut yourself down|exit alfred|quit alfred)\b",
        p,
    ):
        _rule("exit")
        return "__EXIT__"

    # Catch near-miss / garbled voice commands and confirm before executing
    if len(p.split()) <= 4 and "?" not in p:
        near = difflib.get_close_matches(p, _FUZZY_COMMAND_CANDIDATES, n=1, cutoff=0.76)
        if near and near[0] != p:
            _rule("fuzzy_confirm")
            return _request_reversible_confirm(
                "confirmed_replay",
                f"run '{near[0]}'",
                args={"utterance": near[0]},
            )

    return None  # not a built-in command → AI brain


def _is_garble_memory_fact(fact: str) -> bool:
    low = re.sub(r"\s+", " ", (fact or "").strip().lower()).strip(" .?!")
    if len(low) < 4:
        return True
    if low in {
        "it forever can you", "my name", "my name or now", "my name or not",
        "our previous conversation", "what is my name", "what is my name is",
    }:
        return True
    if "just fell" in low and "mohammed" in low:
        return True
    if re.match(r"^(?:my\s+name\s+or\s+|do\s+you\s+remember|what\s+do\s+you\s+remember|what\s+is\s+my\s+)", low):
        return True
    return False


def load_memory() -> list:
    if not os.path.exists(MEMORY_FILE) and MEMORY_FILE != _REPO_MEMORY_FILE and os.path.exists(_REPO_MEMORY_FILE):
        try:
            with open(_REPO_MEMORY_FILE, "r", encoding="utf-8") as rf:
                legacy = json.load(rf)
            cleaned = [
                m for m in (legacy or [])
                if isinstance(m, dict)
                and isinstance(m.get("fact"), str)
                and not _is_garble_memory_fact(m["fact"])
                and not _is_sensitive_secret(m["fact"])
            ]
            if cleaned:
                save_memory(cleaned)
        except Exception:
            pass
    try:
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            items = json.load(f)
            return [
                m for m in items
                if isinstance(m, dict)
                and isinstance(m.get("fact"), str)
                and not _is_garble_memory_fact(m["fact"])
                and not _is_sensitive_secret(m["fact"])
            ]
    except Exception:
        return []


def save_memory(memory: list) -> None:
    parent = os.path.dirname(os.path.abspath(MEMORY_FILE))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(MEMORY_FILE, "w", encoding="utf-8") as f:
        json.dump(memory, f, indent=2)


def _build_runtime_system_prompt(user_query: str = "", live_note: str | None = None) -> str:
    """Inject current date/year, verified live lookup context, memories, and language rules."""
    now = datetime.now()
    base = (
        f"{brain.SYSTEM_PROMPT}\n\n"
        f"Today's real date is {now.strftime('%A, %B %d, %Y')} (year {now.year})."
    )
    preferred = "ta" if LANG.get("stt") == "ta-IN" else "en"
    detected = intelligence.detect_user_language(user_query, preferred=preferred)
    if LANG.get("stt") == "ta-IN" or detected == "tanglish":
        lang_note = intelligence.build_language_guidance(
            "ta" if LANG.get("stt") == "ta-IN" else detected,
            preferred,
            roman_only_for_tts=True,
        )
        base = f"{base}\n\n{lang_note}"
    if live_note:
        if "VERIFIED WEBSITE INSPECTION" in live_note:
            import website_analyzer
            base = f"{base}\n\n{website_analyzer.WEBSITE_BLUEPRINT_PROMPT_GUIDE}"
        base = f"{base}\n\n{live_note}"
    # Share user Custom Instructions from backend SQLite profile if available
    try:
        import sqlite3
        backend_db = os.path.join(_REPO_ROOT, "backend", "alfred.db")
        if os.path.exists(backend_db):
            with sqlite3.connect(backend_db, timeout=1.0) as conn:
                rows = conn.execute(
                    "SELECT key, value FROM user_profile WHERE key IN ('about_user', 'response_style')"
                ).fetchall()
            prof = {k: str(v or "").strip() for k, v in rows}
            lines = []
            if prof.get("about_user"):
                lines.append(f"- About the user: {prof['about_user']}")
            if prof.get("response_style"):
                lines.append(f"- Preferred style: {prof['response_style']}")
            if lines:
                base = f"{base}\n\nUser profile preferences:\n" + "\n".join(lines)
    except Exception:
        pass
    memories = load_memory()
    relevant = intelligence.select_relevant_memories(
        memories, user_query, limit=8, text_key="fact"
    )
    if not relevant:
        return base
    facts = "\n".join(f"- {m['fact']}" for m in relevant if m.get("fact"))
    if not facts:
        return base
    return f"{base}\n\nKnown about the user (use naturally when relevant without repeating verbatim):\n{facts}"


def _timing_line(stt: float | None, first_token: float | None,
                 first_audio: float | None, total: float, backend: str,
                 retries: int = 0) -> str:
    """One line per answer: where the turn's time went, and who answered."""
    def fmt(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.2f}s"

    return (
        f"[timing] stt={fmt(stt)} first_token={fmt(first_token)} "
        f"first_audio={fmt(first_audio)} total={fmt(total)} backend={backend} "
        f"retries={retries}"
    )


_LAST_FULL_REPLY: list[str] = [""]
_ANSWER_LOCK = threading.Lock()


def _extract_primary_fenced_block(text: str) -> str | None:
    blocks = re.findall(r"```(?:[a-zA-Z0-9_-]+)?\n([\s\S]*?)```", text or "")
    if not blocks:
        return None
    best = max(blocks, key=len).strip()
    return best or None


def _copy_text_to_clipboard(text: str) -> bool:
    if not text or os.getenv("PYTEST_CURRENT_TEST"):
        return False
    try:
        import win32clipboard
        import win32con

        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
            return True
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        return False


def _save_blueprint_note(reply_text: str, user_query: str) -> str | None:
    if not reply_text or os.getenv("PYTEST_CURRENT_TEST"):
        return None
    try:
        base_dir = config.DATA_DIR
        if not base_dir:
            return None
        notes_dir = os.path.join(str(base_dir), "notes")
        os.makedirs(notes_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        slug = re.sub(r"[^a-z0-9]+", "_", (user_query or "blueprint").lower()).strip("_")[:28] or "blueprint"
        out_path = os.path.join(notes_dir, f"prompt_{stamp}_{slug}.md")
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(f"# Alfred Reference Blueprint\n\nPrompt: {user_query}\n\n---\n\n{reply_text}\n")
        return out_path
    except Exception:
        return None


def _gather_desktop_live_note(prompt: str) -> str | None:
    """Pre-fetch verified live website/weather/web context for desktop turns."""
    if os.getenv("PYTEST_CURRENT_TEST") or not config.TOOLS_ENABLED:
        return None
    kind, target = intelligence.classify_live_query(prompt)
    if not kind:
        return None
    if kind == "website" and target:
        import website_analyzer
        res = tools.execute_tool("analyze_website", {"url": target})
        return website_analyzer.format_website_inspection_note(res)
    if kind == "weather" and target:
        wx = tools.execute_tool("get_weather", {"city": target})
        if "error" not in wx:
            return (
                f"VERIFIED LIVE WEATHER ({wx.get('city')}): "
                f"{wx.get('temperature_c')}C (feels like {wx.get('feels_like_c')}C), "
                f"{wx.get('condition')}, humidity {wx.get('humidity_percent')}%, wind {wx.get('wind_kmh')} km/h."
            )
    elif kind in ("lookup", "volatile"):
        res = tools.execute_tool("web_lookup", {"query": target or prompt})
        if "error" not in res and res.get("summary") and "No live summary" not in res.get("summary", ""):
            return (
                f"VERIFIED LIVE WEB CONTEXT ({res.get('source', 'Web')} — {res.get('title', prompt)}): "
                f"{res.get('summary')} Use these current facts accurately instead of outdated pre-2025 assumptions."
            )
    return None


def speak_brain_answer(
    prompt: str,
    *,
    speak_output: bool = True,
    attachments: list[dict] | None = None,
) -> None:
    """Stream the brain reply cleanly: speak plain-English explanations sentence by
    sentence, print full Markdown/prompts to the console, stream live into the Duck HUD,
    support multimodal attachments & mid-stream cancellation, skip speaking huge code/prompt
    fences aloud, and auto-copy/save generated prompts.
    """
    tts.clear_stop()
    effective_speak = bool(speak_output) and not HUD.is_voice_muted()
    HUD.set_status("thinking", prompt)
    HUD.begin_stream()
    started = time.time()
    stt = LAST_TIMING.get("stt")
    buf = ""
    parts: list[str] = []
    pending = []            # prefetched clips, at most one ahead of playback
    first_token = None
    first_audio = None
    in_fence = False
    announced_fence = False
    live_note = _gather_desktop_live_note(prompt)
    barge_stopped = False
    remembered_prompt = (
        prompt
        if not attachments
        else f"{prompt} [Attached: {', '.join(str(a.get('name') or 'file') for a in attachments)}]"
    )

    def play_next() -> None:
        nonlocal first_audio
        if tts.is_stopped():
            pending.clear()
            return
        clip = pending.pop(0)
        if first_audio is None:
            first_audio = time.time() - started
        HUD.set_status("speaking", "".join(parts).strip() or prompt)
        speak_clip(clip)

    def queue_spoken_sentences(text_chunk: str, flush_partial: bool = False) -> None:
        nonlocal buf
        if not effective_speak:
            buf = ""
            return
        buf += text_chunk
        while True:
            m = _SENTENCE_END.search(buf)
            if not m:
                break
            sent = buf[: m.end()].strip()
            buf = buf[m.end():]
            if sent:
                pending.append(tts.prefetch(sent))
                if len(pending) >= 2:
                    play_next()
        if flush_partial:
            rem = buf.strip()
            buf = ""
            if rem and not tts.is_stopped():
                pending.append(tts.prefetch(rem))

    try:
        desktop_models = brain.gemini_models()
        if not brain.GEMINI_MODELS.strip():
            desktop_models = list(dict.fromkeys([
                brain.GEMINI_MODEL,
                "gemini-3-flash-preview",
                "gemini-flash-lite-latest",
            ]))
        printed_header = False
        carry = ""
        runtime_sys = _build_runtime_system_prompt(prompt, live_note=live_note)
        token_stream = None
        if attachments:
            mm = _backend_app_module("multimodal")
            text_prefix, binary_parts = mm.build_text_attachment_context(attachments)
            effective_prompt = f"{text_prefix}\n\n{prompt}" if text_prefix else prompt
            if binary_parts:
                token_stream = mm.stream_with_attachments(
                    effective_prompt,
                    list(HISTORY),
                    runtime_sys,
                    binary_parts,
                    max_tokens=3072,
                    temperature=0.35,
                    models=desktop_models,
                )
            else:
                token_stream = brain.ask_stream(
                    effective_prompt,
                    history=list(HISTORY),
                    system=runtime_sys,
                    max_tokens=3072,
                    models=desktop_models,
                    temperature=0.35,
                    max_tool_rounds=4,
                )
        else:
            token_stream = brain.ask_stream(
                prompt,
                history=list(HISTORY),
                system=runtime_sys,
                max_tokens=3072,
                models=desktop_models,
                temperature=0.35,
                max_tool_rounds=4,
            )

        barge_stopped = False
        with _barge_in_guard(effective_speak) as voice_stopped_evt:
            for piece in token_stream:
                if (effective_speak and tts.is_stopped()) or voice_stopped_evt.is_set() or HUD.poll_stop_generation():
                    break
                if first_token is None:
                    first_token = time.time() - started
                parts.append(piece)
                HUD.stream_token(piece)

                if not effective_speak and not os.getenv("PYTEST_CURRENT_TEST"):
                    if not printed_header:
                        print("\nAlfred:\n", end="", flush=True)
                        printed_header = True
                    print(piece, end="", flush=True)
                    continue

                # Split around fenced code/prompt blocks (``` ... ```) cleanly so voice doesn't read code aloud.
                work = carry + piece
                carry = ""
                if work.endswith("`") and not work.endswith("```"):
                    tail_ticks = len(work) - len(work.rstrip("`"))
                    if tail_ticks < 3:
                        carry = work[-tail_ticks:]
                        work = work[:-tail_ticks]

                while "```" in work:
                    pre, post = work.split("```", 1)
                    if not in_fence:
                        if pre:
                            queue_spoken_sentences(pre, flush_partial=True)
                        in_fence = True
                    else:
                        in_fence = False
                        if not announced_fence and not tts.is_stopped():
                            announced_fence = True
                            pending.append(tts.prefetch(
                                "I've printed the complete prompt on your screen and copied it to your clipboard."
                            ))
                            if len(pending) >= 2:
                                play_next()
                    work = post

                if not in_fence and work:
                    queue_spoken_sentences(work, flush_partial=False)

            if carry and not in_fence and not voice_stopped_evt.is_set():
                queue_spoken_sentences(carry, flush_partial=False)
            if buf.strip() and not in_fence and effective_speak and not tts.is_stopped() and not voice_stopped_evt.is_set():
                pending.append(tts.prefetch(buf.strip()))
            while pending and effective_speak and not tts.is_stopped() and not voice_stopped_evt.is_set():
                play_next()
            barge_stopped = voice_stopped_evt.is_set()

        full_reply = "".join(parts).strip()
        if full_reply:
            _LAST_FULL_REPLY[0] = full_reply
            if effective_speak and ("```" in full_reply or len(full_reply) > 320):
                print(f"\nAlfred:\n{full_reply}\n", flush=True)
            elif not effective_speak and printed_header:
                print("\n", flush=True)

            fenced = _extract_primary_fenced_block(full_reply)
            if fenced and len(fenced) >= 120:
                if _copy_text_to_clipboard(fenced):
                    print("[Copied build prompt/code block to clipboard — Ctrl+V anywhere]")
                    HUD.append_chat("system", "Copied build prompt to clipboard (Ctrl+V ready).")
                saved_path = _save_blueprint_note(full_reply, prompt)
                if saved_path:
                    print(f"[Saved full blueprint to {saved_path}]")
                    HUD.append_chat("system", f"Saved blueprint -> {saved_path}")
    except Exception as exc:
        err_msg = f"Sorry, I couldn't finish that request: {exc}"
        parts.append(err_msg)
        HUD.append_chat("system", err_msg)
    finally:
        final_str = "".join(parts).strip()
        HUD.end_stream(final_str)
        if barge_stopped:
            _ack_voice_stop()
        else:
            HUD.set_status("online", final_str[:160] or "Alfred is online")
        print(_timing_line(stt, first_token, first_audio,
                           time.time() - started, brain.backend_name(),
                           brain.LAST_ANSWER.get("retries", 0)))
    _remember_turn(remembered_prompt, "".join(parts).strip())


def answer_utterance(
    text: str,
    wake_heard: bool,
    *,
    speak_output: bool = True,
    attachments: list[dict] | None = None,
) -> str:
    """Route one utterance: built-in command or streaming AI brain.

    Returns 'command', 'brain', or 'exit'. Logs the action taken.
    """
    if attachments:
        speak_brain_answer(text, speak_output=speak_output, attachments=attachments)
        _log(text, "brain_multimodal",
             backend=brain.LAST_ANSWER.get("backend"),
             model=brain.LAST_ANSWER.get("model"),
             retries=brain.LAST_ANSWER.get("retries", 0))
        return "brain"
    reply = handle_command(text, wake_heard=wake_heard)
    if reply == "__EXIT__":
        _log(text, "exit")
        return "exit"
    if reply is None:
        if speak_output:
            speak_brain_answer(text)
        else:
            speak_brain_answer(text, speak_output=False)
        # Log which backend and model actually answered, and whether a retry
        # or a fallback was needed to get there.
        _log(text, "brain",
             backend=brain.LAST_ANSWER.get("backend"),
             model=brain.LAST_ANSWER.get("model"),
             retries=brain.LAST_ANSWER.get("retries", 0))
        return "brain"
    # Log which regex/command matched, plus the URL for any web action.
    _log(text, "command", **{k: v for k, v in LAST_MATCH.items() if v})
    HUD.append_chat("assistant", reply)
    if reply:
        _LAST_FULL_REPLY[0] = reply
    if speak_output and not HUD.is_voice_muted():
        speak(reply)
    else:
        print(f"Alfred: {reply}")
    return "command"


def _maybe_language_switch(text: str) -> str | None:
    """Handle 'speak tamil' / 'change language into english'. Returns reply or None."""
    m = _LANG_RE.search(text)
    if not m:
        return None
    _rule("language")
    picked = (m.group(1) or m.group(2) or m.group(0)).lower()
    lang = "tamil" if "tamil" in picked else "english"
    profile = LANG_PROFILES[lang]
    LANG["stt"], LANG["tts"] = profile["stt"], profile["tts"]
    tts.set_voice(profile["tts"])
    _log(text, f"lang:{lang}")
    return f"Okay, switching to {lang.capitalize()}."


def _exit_sequence() -> None:
    speak("See you.")
    HUD.stop()
    sys.exit(0)


def _exit_on_dismiss() -> None:
    """Immediately silence audio and shut down Alfred when user clicks the mascot X button."""
    tts.stop_speaking()
    HUD.stop()
    _log("", "hud_dismiss")
    print("[Alfred dismissed — going offline]")
    sys.exit(0)


def _session_utterance(recognizer, source, text: str) -> None:
    """Handle one utterance inside an active session (wake phrase already stripped)."""
    if _CALIBRATE_RE.search(text):
        recalibrate(recognizer, source)
        speak("Mic recalibrated.")
        _log(text, "calibrate")
        return

    lang_reply = _maybe_language_switch(text)
    if lang_reply:
        HUD.append_chat("user", text)
        HUD.append_chat("assistant", lang_reply)
        speak(lang_reply)
        return

    HUD.append_chat("user", text)
    action = answer_utterance(text, wake_heard=True)
    if action == "exit":
        _exit_sequence()


def _log_session(event: str, reason: str) -> None:
    """Record a session start/end and why, in command_log.jsonl."""
    _log("", f"session:{event}:{reason}")


def active_session(recognizer, source, first: str | None = None,
                   timeout: float | None = None) -> str:
    """After the wake phrase: keep listening and answering until idle.

    The deadline is refreshed *after* Alfred finishes speaking, so his own
    reply time never eats the window. A misheard utterance never ends the
    session. Returns the end reason ('idle_timeout' | 'interrupted' | 'exit').
    """
    if timeout is None:
        timeout = config.SESSION_TIMEOUT
    deadline = time.time() + timeout
    pending = first
    reason = "idle_timeout"
    _log_session("start", "wake_phrase")
    print(f"[session start — quiet for {timeout:.0f}s ends it]")

    try:
        while True:
            if HUD.is_dismissed() or HUD.poll_dismiss():
                reason = "dismissed"
                _exit_on_dismiss()
            if pending is None and time.time() >= deadline:
                break
            if pending is not None:
                text, pending = pending, None
            else:
                hud_ans = HUD.poll_confirm()
                if hud_ans:
                    text = hud_ans
                else:
                    HUD.set_status("listening", "Listening...", pending_confirm=bool(PENDING.get("action")))
                    remaining = max(2.0, deadline - time.time())
                    result = listen(
                        recognizer, source, always_on=True,
                        timeout=min(config.SESSION_LISTEN_TIMEOUT, remaining),
                        phrase_limit=config.SESSION_PHRASE_TIME_LIMIT,
                    )
                    if HUD.is_dismissed() or HUD.poll_dismiss():
                        reason = "dismissed"
                        _exit_on_dismiss()
                    if result.reason == "not_understood":
                        deadline = max(deadline, time.time() + config.SESSION_MISS_GRACE)
                        continue
                    if result.text is None:
                        if time.time() >= deadline:
                            break
                        continue
                    text = result.text
            # Re-arming with the wake phrase extends the session window.
            matched, remainder = wake.detect_wake(text, session_active=True)
            if matched and not remainder:
                speak("Yeah?")
                _log(text, "wake")
                deadline = time.time() + timeout
                continue
            if matched:
                text = remainder
            if _looks_incomplete_utterance(text):
                cont = listen(
                    recognizer, source, always_on=True,
                    timeout=2.2,
                    phrase_limit=10.0,
                )
                if cont.text:
                    text = f"{text} {cont.text}".strip()
            _session_utterance(recognizer, source, text)
            # The timer starts only now — after Alfred has finished speaking.
            deadline = time.time() + timeout
    except KeyboardInterrupt:
        reason = "interrupted"
        raise
    except SystemExit:
        reason = "exit"
        raise
    finally:
        _log_session("end", reason)
        print(f"[session end — {reason}]")
    return reason


def _voice_loop(recognizer, source, always_on: bool) -> None:
    """Main voice loop shared by wake-phrase and always-on modes."""
    detector = None if always_on else wakeword.create_detector()

    while True:
        if HUD.is_dismissed() or HUD.poll_dismiss():
            _exit_on_dismiss()
        try:
            if detector is not None:
                # Local wake-word engine — no transcription until triggered.
                if not detector.listen(timeout=8):
                    continue
                if HUD.is_dismissed() or HUD.poll_dismiss():
                    _exit_on_dismiss()
                speak("Yeah?")
                active_session(recognizer, source)
                continue

            HUD.set_status("online", "Alfred is online")
            result = listen(
                recognizer,
                source,
                always_on=always_on,
                phrase_limit=(
                    config.SESSION_PHRASE_TIME_LIMIT if always_on else None
                ),
            )
        except KeyboardInterrupt:
            speak("Okay, shutting down.")
            HUD.stop()
            break
        if HUD.is_dismissed() or HUD.poll_dismiss():
            _exit_on_dismiss()
        text = result.text
        if text is None:
            continue

        if always_on:
            # Every utterance is fair game; wake phrase still gets stripped.
            matched, remainder = wake.detect_wake(text, session_active=False)
            if matched and not remainder:
                speak("Yeah?")
                _log(text, "wake")
                continue
            if matched:
                text = remainder
            if _looks_incomplete_utterance(text):
                cont = listen(
                    recognizer,
                    source,
                    always_on=True,
                    timeout=2.2,
                    phrase_limit=10.0,
                )
                if cont.text:
                    text = f"{text} {cont.text}".strip()
            if _CALIBRATE_RE.search(text):
                recalibrate(recognizer, source)
                speak("Mic recalibrated.")
                _log(text, "calibrate")
                continue
            lang_reply = _maybe_language_switch(text)
            if lang_reply:
                speak(lang_reply)
                continue
            action = answer_utterance(text, wake_heard=matched)
            if action == "exit":
                speak("See you.")
                break
            continue

        # Wake-phrase mode: ignore everything that isn't "Hey Alfred" unless hotkey pressed.
        if HUD.poll_hotkey():
            speak("Yeah?")
            _log("", "hotkey_wake")
            active_session(recognizer, source, first=None)
            continue
        matched, remainder = wake.detect_wake(text, session_active=False)
        if matched:
            speak("Yeah?")
            _log(text, "wake")
            active_session(recognizer, source, first=remainder or None)
        else:
            print("[ignored — no wake phrase]")
            _log(text, "ignored")


def _build_screen_attachment() -> tuple[dict | None, str]:
    """Safely capture active window screenshot via jarvis_features for Duck attachment."""
    ok, raw_bytes, msg = jarvis_features.capture_screen_for_vision()
    if not ok or not raw_bytes:
        return None, msg or "Could not capture screen right now."
    import base64
    import io

    mime = "image/png"
    out_bytes = raw_bytes
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.thumbnail((1280, 1280))
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="JPEG", quality=84, optimize=True)
            out_bytes = buf.getvalue()
            mime = "image/jpeg"
    except Exception:
        pass
    ext = "jpg" if mime == "image/jpeg" else "png"
    return {
        "name": f"screen_capture.{ext}",
        "mime_type": mime,
        "data_base64": base64.b64encode(out_bytes).decode("ascii"),
        "kind": "image",
    }, ""


def _handle_hud_ui_command(cmd: str) -> None:
    if cmd == "new":
        HISTORY.clear()
        _ACTIVE_SESSION_ID[0] = ""
        _sync_sessions_to_hud()
        print("[Started fresh conversation]")
    elif cmd == "refresh_sessions":
        _sync_sessions_to_hud()
    elif cmd.startswith("load_session:"):
        sid = cmd.split(":", 1)[1].strip()
        if sid:
            _switch_desktop_session(sid)
    elif cmd == "capture_screen":
        att, err = _build_screen_attachment()
        if err:
            HUD.append_chat("system", err)
        elif att:
            HUD.add_attachment(att)
            HUD.append_chat("system", "Attached active screen screenshot.")
    elif cmd == "stop_gen":
        tts.stop_speaking()
        HUD.append_chat("system", "Generation stopped.")
    elif cmd == "mute":
        tts.stop_speaking()
        print("[Voice muted from Duck HUD]")
    elif cmd == "voice":
        print("[Voice enabled from Duck HUD]")
    elif cmd == "copy":
        last_rep = _LAST_FULL_REPLY[0]
        if not last_rep:
            HUD.append_chat("system", "Nothing to copy yet.")
            return
        target_clip = _extract_primary_fenced_block(last_rep) or last_rep
        if _copy_text_to_clipboard(target_clip):
            print("[Copied last prompt/reply to clipboard]")
            HUD.append_chat("system", "Copied to clipboard (Ctrl+V ready).")
        else:
            HUD.append_chat("system", "Clipboard unavailable.")


def _process_user_input(
    raw_text: str,
    *,
    from_hud: bool = False,
    silent_flag: list[bool] | None = None,
    attachments: list[dict] | None = None,
) -> bool:
    """Handle one typed message (from Duck HUD box or terminal stdin). Returns False to exit."""
    clean = (raw_text or "").strip()
    if not clean and not attachments:
        return True
    if not clean and attachments:
        clean = "Analyze the attached file(s) and explain clearly."
    low = clean.lower()
    if not attachments:
        if low in ("exit", "quit"):
            _log(clean, "exit")
            if not (silent_flag and silent_flag[0]) and not HUD.is_voice_muted():
                speak("See you.")
            return False
        if low in ("/new", "/clear"):
            _handle_hud_ui_command("new")
            if not from_hud:
                HUD.append_chat("system", "Started fresh conversation.")
            return True
        if low == "/mute":
            if silent_flag:
                silent_flag[0] = True
            HUD.set_voice_muted(True)
            _handle_hud_ui_command("mute")
            return True
        if low == "/voice":
            if silent_flag:
                silent_flag[0] = False
            HUD.set_voice_muted(False)
            _handle_hud_ui_command("voice")
            return True
        if low == "/copy":
            _handle_hud_ui_command("copy")
            return True

    if low.startswith("/website "):
        target_site = clean.split(None, 1)[1].strip()
        if target_site:
            clean = (
                f"Analyze {target_site} in simple English (sections, design, colors, UI, features) "
                "and generate a complete copy-ready AI build prompt so I can build a similar website."
            )

    matched, remainder = wake.detect_wake(clean, session_active=False) if not attachments else (False, "")
    is_silent = bool(silent_flag and silent_flag[0]) or HUD.is_voice_muted()
    if matched and not remainder:
        if not from_hud:
            HUD.append_chat("user", clean)
        HUD.append_chat("assistant", "Yeah?")
        if not is_silent:
            speak("Yeah?")
        else:
            print("Alfred: Yeah?")
        _log(clean, "wake")
        return True

    text = remainder if matched else clean
    if not from_hud:
        HUD.append_chat("user", text)

    if not attachments:
        lang_reply = _maybe_language_switch(text)
        if lang_reply:
            HUD.append_chat("assistant", lang_reply)
            if not is_silent:
                speak(lang_reply)
            else:
                print(f"Alfred: {lang_reply}")
            return True

    with _ANSWER_LOCK:
        if attachments:
            action = answer_utterance(text, wake_heard=True, speak_output=not is_silent, attachments=attachments)
        else:
            action = answer_utterance(text, wake_heard=True, speak_output=not is_silent)
    if action == "exit":
        if not is_silent:
            speak("See you.")
        return False
    return True


def _start_hud_background_worker() -> threading.Event:
    stop_evt = threading.Event()

    def _worker() -> None:
        while not stop_evt.is_set() and not HUD.is_dismissed():
            ui_cmd = HUD.poll_ui_command()
            while ui_cmd is not None:
                _handle_hud_ui_command(ui_cmd)
                ui_cmd = HUD.poll_ui_command()

            conf = HUD.poll_confirm()
            if conf in ("yes", "no"):
                with _ANSWER_LOCK:
                    res = handle_command(conf, wake_heard=True)
                if res:
                    HUD.append_chat("assistant", res)
                    if not HUD.is_voice_muted():
                        speak(res)

            payload = HUD.poll_input_payload()
            if payload:
                should_continue = _process_user_input(
                    str(payload.get("text") or ""),
                    from_hud=True,
                    attachments=payload.get("attachments") or None,
                )
                if not should_continue:
                    _exit_on_dismiss()
                    return
            stop_evt.wait(0.1)

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    return stop_evt


def main() -> None:
    global HUD
    always_on = "--always" in sys.argv
    chat_mode = "--chat" in sys.argv
    text_mode = "--text" in sys.argv or chat_mode
    silent_flag = ["--silent" in sys.argv or chat_mode]

    if "--list-mics" in sys.argv:
        _list_microphones()
        return

    if "--mic-meter" in sys.argv:
        sys.exit(_mic_meter(_mic_meter_seconds(sys.argv)))

    if "--models" in sys.argv:
        _models_mode(sys.argv)
        return

    if "--compare" in sys.argv:
        _compare_mode(sys.argv)
        return

    if not os.getenv("PYTEST_CURRENT_TEST") and "--no-hud" not in sys.argv:
        try:
            HUD = hud.JarvisHud(
                on_stop_speaking=tts.stop_speaking,
                on_dismiss=tts.stop_speaking,
                initial_muted=silent_flag[0],
                start_expanded=chat_mode,
            )
            HUD.start()
            HUD.set_status("online", f"Alfred online ({brain.backend_name()})")
            _sync_sessions_to_hud()
        except Exception:
            HUD = hud.NullHud()

    jarvis_features.TIMERS.set_callback(lambda msg: (HUD.append_chat("assistant", msg), speak(msg)))
    if not silent_flag[0]:
        tts.warmup()
        speak(f"{NAME} here. Brain: {brain.backend_name()}. What do you need?")
    else:
        print(f"{NAME} ready (Brain: {brain.backend_name()}). Duck floating chat is live.")

    if text_mode:
        import queue as _q
        stdin_q: _q.Queue[str | None] = _q.Queue()

        def _read_stdin() -> None:
            while True:
                try:
                    line = input("YOU: ")
                    stdin_q.put(line)
                except (EOFError, KeyboardInterrupt):
                    stdin_q.put(None)
                    break

        threading.Thread(target=_read_stdin, daemon=True).start()
        print("\nChat active (type in the Duck box or terminal; /website <url>, /copy, /new, /mute, exit).\n")
        stdin_alive = True
        while True:
            if HUD.is_dismissed() or HUD.poll_dismiss():
                _exit_on_dismiss()
                break

            ui_cmd = HUD.poll_ui_command()
            while ui_cmd is not None:
                if ui_cmd == "mute":
                    silent_flag[0] = True
                elif ui_cmd == "voice":
                    silent_flag[0] = False
                _handle_hud_ui_command(ui_cmd)
                ui_cmd = HUD.poll_ui_command()

            conf = HUD.poll_confirm()
            if conf in ("yes", "no"):
                _process_user_input(conf, from_hud=True, silent_flag=silent_flag)

            hud_payload = HUD.poll_input_payload()
            if hud_payload:
                if not _process_user_input(
                    str(hud_payload.get("text") or ""),
                    from_hud=True,
                    silent_flag=silent_flag,
                    attachments=hud_payload.get("attachments") or None,
                ):
                    break
                continue

            if stdin_alive:
                try:
                    line = stdin_q.get(timeout=0.08)
                except _q.Empty:
                    continue
                if line is None:
                    stdin_alive = False
                    continue
                if not _process_user_input(line, from_hud=False, silent_flag=silent_flag):
                    break
            else:
                time.sleep(0.08)

        HUD.stop()
        return

    worker_stop = _start_hud_background_worker()
    try:
        recognizer = sr.Recognizer()
        apply_listen_settings(recognizer)
        source = make_source(sample_rate=16000)
        print(f"Microphone: {_mic_label(config.MIC_INDEX)}")
        print(check_vad_status(source))

        print(f"Listening: pause={recognizer.pause_threshold:.2f}s "
              f"phrase_limit={config.PHRASE_TIME_LIMIT:.1f}s "
              f"in_session_limit={config.SESSION_PHRASE_TIME_LIMIT:.1f}s "
              f"non_speaking={recognizer.non_speaking_duration:.2f}s "
              f"dyn_energy={recognizer.dynamic_energy_threshold} "
              f"end_of_phrase={'vad' if config.VAD_ENABLED else 'energy'} "
              f"hangover={config.VAD_HANGOVER:.2f}s")
        print("Calibrating for ambient noise once — please stay quiet for a moment...")
        threshold = calibrate(recognizer, source, duration=1.0)
        print(f"[energy threshold: {threshold:.0f} — calibrated once at startup]")

        _LIVE_AUDIO["recognizer"] = recognizer
        _LIVE_AUDIO["source"] = source
        _voice_loop(recognizer, source, always_on)
    finally:
        _LIVE_AUDIO["recognizer"] = None
        _LIVE_AUDIO["source"] = None
        worker_stop.set()


if __name__ == "__main__":
    main()
