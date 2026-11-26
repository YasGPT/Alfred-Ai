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

import json
import os
import re
import subprocess
import sys
import time
import webbrowser
from collections import deque
from datetime import datetime
from typing import NamedTuple

import requests
import speech_recognition as sr

import brain
import config
import tools
import tts

import vad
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
_LANG_RE = re.compile(r"\b(speak|switch|change|language|mode|in)\s+(tamil|english|tamil)\b|\b(tamil|english)\s+(mode|please|language)\b")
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
    "tamil": {"stt": "ta-IN", "tts": "ta-IN-ValluvarNeural"},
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


def speak(text: str) -> None:
    """Speak text aloud (neural voice w/ SAPI fallback), also print it.

    Blocking: the microphone is only opened inside listen(), so Alfred's
    own voice is never captured while he speaks.
    """
    if text == "__EXIT__":
        return
    tts.speak(text)


def speak_clip(clip) -> str:
    """Play one already-prefetched sentence (blocks until it finishes)."""
    return tts.play_clip(clip)


def _remember_turn(user_text: str, reply: str) -> None:
    HISTORY.append({"role": "user", "content": user_text})
    HISTORY.append({"role": "assistant", "content": reply})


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
                    timeout: float, phrase_limit: float) -> "vad.Capture":
    """Record one phrase: voice activity first, energy only if that can't run.

    The energy path cannot say when speech started, so it reports n/a there.
    The VAD path knows both ends and stops VAD_HANGOVER (0.7s) after speech.
    """
    if config.VAD_ENABLED:
        try:
            return vad.capture(source, timeout=timeout, phrase_limit=phrase_limit,
                               hangover=config.VAD_HANGOVER,
                               aggressiveness=config.VAD_AGGRESSIVENESS)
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


def listen(recognizer: sr.Recognizer, source: sr.Microphone, always_on: bool,
           timeout: float = 8, phrase_limit: float | None = None) -> ListenResult:
    """Listen once. Never recalibrates — that happens at startup / 'recalibrate'.

    Prints exactly one diagnostic line: the listen parameters and the reason
    this listen ended.
    """
    if phrase_limit is None:
        phrase_limit = config.PHRASE_TIME_LIMIT
    if not always_on:
        print("\n[Listening for wake phrase...]")
    started = time.time()
    text = None
    reason = "unknown"
    speak_after = None
    stt_elapsed = None
    capture = None
    try:
        capture = _capture_phrase(recognizer, source, timeout, phrase_limit)
        audio = capture.audio
        empty = isinstance(audio, sr.AudioData) and not audio.get_raw_data()
        if empty:
            # The window closed without a single voiced frame: nothing to send.
            reason = "timeout_no_speech"
            STT_STATS["no_speech"] += 1
        else:
            try:
                stt_started = time.time()
                text = (recognizer.recognize_google(audio, language=LANG["stt"]) or "")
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
    "open_app": "open allowlisted apps",
    "close_app": "close apps",
    "set_volume": "adjust volume",
    "mute_volume": "mute or unmute",
}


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
        elif p in CONFIRM_WORDS or any(p == w for w in CONFIRM_WORDS):
            return _run_confirmed(PENDING["action"])
        else:
            PENDING.update(action=None, tool=None, arg_hash=None, description=None, expires=0.0, wake_heard=False)
            return "Cancelled."

    if not p:
        return "Yeah?"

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

    if re.search(r"open (notepad|calculator|paint|explorer|file explorer|cmd|terminal)", p):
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

    if p.startswith("remember that ") or " remember " in p:
        _rule("remember")
        fact = p.split("remember", 1)[1].replace("that", "").strip(" .")
        memory = load_memory()
        memory.append({"fact": fact, "time": datetime.now().isoformat()})
        save_memory(memory)
        return f"Got it — {fact}."

    if "what do you remember" in p or "what did i tell you" in p:
        _rule("recall")
        memory = load_memory()
        if memory:
            latest = "; ".join(m["fact"] for m in memory[-3:])
            return f"You told me: {latest}."
        return "You haven't told me anything to remember yet."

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


    if re.search(r"\b(bye|goodbye|good night|see you|farewell)\b", p):
        _rule("exit")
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


def speak_brain_answer(prompt: str) -> None:
    """Stream the brain reply, speaking each sentence while the next is
    synthesized: only one sentence is ever kept ahead of playback, so the
    next clip's download overlaps the current clip's audio."""
    started = time.time()
    stt = LAST_TIMING.get("stt")
    buf = ""
    parts = []
    pending = []            # prefetched clips, at most one ahead of playback
    first_token = None
    first_audio = None

    def play_next() -> None:
        nonlocal first_audio
        clip = pending.pop(0)
        if first_audio is None:
            first_audio = time.time() - started
        speak_clip(clip)

    try:
        for piece in brain.ask_stream(prompt, history=list(HISTORY)):
            if first_token is None:
                first_token = time.time() - started
            parts.append(piece)
            buf += piece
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
        tail = buf.strip()
        if tail:
            pending.append(tts.prefetch(tail))
        while pending:
            play_next()
    finally:
        # Read the backend now: the answering model is only known once the
        # stream starts, and a retry or fallback may have moved it.
        print(_timing_line(stt, first_token, first_audio,
                           time.time() - started, brain.backend_name(),
                           brain.LAST_ANSWER.get("retries", 0)))
    _remember_turn(prompt, "".join(parts).strip())


def answer_utterance(text: str, wake_heard: bool) -> str:
    """Route one utterance: built-in command or streaming AI brain.

    Returns 'command', 'brain', or 'exit'. Logs the action taken.
    """
    reply = handle_command(text, wake_heard=wake_heard)
    if reply == "__EXIT__":
        _log(text, "exit")
        return "exit"
    if reply is None:
        speak_brain_answer(text)
        # Log which backend and model actually answered, and whether a retry
        # or a fallback was needed to get there.
        _log(text, "brain",
             backend=brain.LAST_ANSWER.get("backend"),
             model=brain.LAST_ANSWER.get("model"),
             retries=brain.LAST_ANSWER.get("retries", 0))
        return "brain"
    # Log which regex/command matched, plus the URL for any web action.
    _log(text, "command", **{k: v for k, v in LAST_MATCH.items() if v})
    speak(reply)
    return "command"


def _maybe_language_switch(text: str) -> str | None:
    """Handle 'speak tamil' / 'speak english'. Returns reply or None."""
    m = _LANG_RE.search(text)
    if not m:
        return None
    _rule("language")
    lang = "tamil" if "tamil" in m.group(0) else "english"
    profile = LANG_PROFILES[lang]
    LANG["stt"], LANG["tts"] = profile["stt"], profile["tts"]
    tts.set_voice(profile["tts"])
    _log(text, f"lang:{lang}")
    return f"Okay, switching to {lang.capitalize()}."


def _exit_sequence() -> None:
    speak("See you.")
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
        speak(lang_reply)
        return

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
            if pending is None and time.time() >= deadline:
                break
            if pending is not None:
                text, pending = pending, None
            else:
                # Never listen far past the deadline.
                remaining = max(2.0, deadline - time.time())
                result = listen(
                    recognizer, source, always_on=True,
                    timeout=min(config.SESSION_LISTEN_TIMEOUT, remaining),
                    phrase_limit=config.SESSION_PHRASE_TIME_LIMIT,
                )
                if result.reason == "not_understood":
                    # Garble must not end the session: grant a grace window
                    # so the next attempt isn't cut short.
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
        try:
            if detector is not None:
                # Local wake-word engine — no transcription until triggered.
                if not detector.listen(timeout=8):
                    continue
                speak("Yeah?")
                active_session(recognizer, source)
                continue

            result = listen(recognizer, source, always_on=always_on)
        except KeyboardInterrupt:
            speak("Okay, shutting down.")
            break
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

        # Wake-phrase mode: ignore everything that isn't "Hey Alfred".
        matched, remainder = wake.detect_wake(text, session_active=False)
        if matched:
            speak("Yeah?")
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

    if "--mic-meter" in sys.argv:
        sys.exit(_mic_meter(_mic_meter_seconds(sys.argv)))

    if "--models" in sys.argv:
        _models_mode(sys.argv)
        return

    if "--compare" in sys.argv:
        _compare_mode(sys.argv)
        return

    tts.warmup()
    speak(f"{NAME} here. Brain: {brain.backend_name()}. What do you need?")

    if text_mode:
        print("\nText mode — type commands, 'exit' to quit.\n")
        while True:
            text = input("YOU: ").strip().lower()
            if not text:
                continue
            if text in ("exit", "quit"):
                _log(text, "exit")
                speak("See you.")
                break
            matched, remainder = wake.detect_wake(text, session_active=False)
            if matched and not remainder:
                speak("Yeah?")
                _log(text, "wake")
                continue
            if matched:
                text = remainder
            lang_reply = _maybe_language_switch(text)
            if lang_reply:
                speak(lang_reply)
                continue
            action = answer_utterance(text, wake_heard=matched)
            if action == "exit":
                speak("See you.")
                break
        return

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

    _voice_loop(recognizer, source, always_on)


if __name__ == "__main__":
    main()
