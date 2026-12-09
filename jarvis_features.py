"""Jarvis desktop companion helpers: timers, safe screen vision, clipboard guard,
Windows UIAutomation Chrome tabs, and allowlisted user routines.
"""

from __future__ import annotations

import io
import json
import os
import re
import threading
import time
from typing import Any, Callable

import config

_SENSITIVE_TEXT_RE = re.compile(
    r"(?:\b(?:password|passcode|passphrase|otp|cvv|pin\s*[:=]|api[_\s-]?key|secret[_\s-]?key|"
    r"bearer\s+[a-z0-9._-]+|aadhaar|pan\s+card)\b|AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z]{16,})",
    re.IGNORECASE,
)

_SENSITIVE_WINDOW_RE = re.compile(
    r"(?:password|bitwarden|1password|lastpass|keepass|keychain|credential|bank|"
    r"myaccount\.google\.com|\.env\b|private\s+browsing|incognito|inprivate|"
    r"browsing\s+history|chrome://history|edge://history)",
    re.IGNORECASE,
)


def parse_duration_seconds(text: str) -> int | None:
    """Parse phrases like '5 minutes', '30 seconds', '1 hour 15 minutes' -> total seconds."""
    if not text or not isinstance(text, str):
        return None
    low = text.lower()
    total = 0
    matched = False
    for num, unit in re.findall(r"(\d+)\s*(hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s)\b", low):
        val = int(num)
        matched = True
        if unit.startswith("h"):
            total += val * 3600
        elif unit.startswith("m"):
            total += val * 60
        else:
            total += val
    if not matched or total <= 0:
        return None
    return min(total, 24 * 3600)


_UNIT_PART = r"\d+\s*(?:hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s)\b"
_DURATION_CHUNK_RE = re.compile(
    rf"^\s*(?P<dur>{_UNIT_PART}(?:\s*(?:,?\s*\band\b\s+|,\s*|\s+){_UNIT_PART})*)\s*(?P<rest>.*)$",
    re.IGNORECASE,
)


def parse_duration_and_label(text: str) -> tuple[str, str]:
    """Split '<duration> [called/named/for/to] <label>' into (duration_text, clean_label)."""
    raw = re.sub(r"\s+", " ", (text or "")).strip()
    if not raw:
        return "", "Timer"
    m = _DURATION_CHUNK_RE.match(raw)
    if not m:
        return raw, "Timer"
    dur = m.group("dur").strip()
    rest = (m.group("rest") or "").strip()
    rest = re.sub(r"^(?:called|named|for|to)\s+", "", rest, flags=re.IGNORECASE).strip()
    label = rest if rest and rest.lower() not in {"timer", "a timer"} else "Timer"
    return dur, label


class TimerManager:
    """Thread-safe local timer/reminder scheduler with spoken callback."""

    def __init__(self, on_fire: Callable[[str], None] | None = None):
        self._lock = threading.Lock()
        self._timers: dict[int, dict[str, Any]] = {}
        self._next_id = 1
        self._on_fire = on_fire

    def set_callback(self, on_fire: Callable[[str], None]) -> None:
        self._on_fire = on_fire

    def schedule(self, seconds: int, label: str = "Timer") -> dict[str, Any]:
        seconds = max(1, min(86400, int(seconds)))
        clean_label = re.sub(r"\s+", " ", (label or "Timer")).strip()[:80] or "Timer"
        with self._lock:
            tid = self._next_id
            self._next_id += 1
            fires_at = time.time() + seconds
            timer = threading.Timer(seconds, self._trigger, args=(tid,))
            timer.daemon = True
            self._timers[tid] = {
                "id": tid,
                "label": clean_label,
                "seconds": seconds,
                "fires_at": fires_at,
                "timer": timer,
            }
            timer.start()
        return {"id": tid, "label": clean_label, "seconds": seconds, "fires_at": fires_at}

    def _trigger(self, tid: int) -> None:
        with self._lock:
            entry = self._timers.pop(tid, None)
        if not entry:
            return
        msg = f"Time's up: {entry['label']}."
        print(f"\n[timer] {msg}")
        if self._on_fire:
            try:
                self._on_fire(msg)
            except Exception:
                pass

    def list_active(self) -> list[dict[str, Any]]:
        now = time.time()
        with self._lock:
            items = []
            for entry in self._timers.values():
                rem = max(0, int(round(entry["fires_at"] - now)))
                items.append({
                    "id": entry["id"],
                    "label": entry["label"],
                    "remaining_seconds": rem,
                })
        return items

    def cancel(self, query: str | None = None) -> int:
        needle = (query or "").strip().lower()
        cancelled = 0
        with self._lock:
            for tid in list(self._timers.keys()):
                entry = self._timers[tid]
                if not needle or needle in entry["label"].lower() or str(tid) == needle:
                    entry["timer"].cancel()
                    del self._timers[tid]
                    cancelled += 1
        return cancelled


TIMERS = TimerManager()


def _active_window_title() -> str:
    try:
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        return (win32gui.GetWindowText(hwnd) or "").strip()
    except Exception:
        return ""


def is_sensitive_text(text: str) -> bool:
    return bool(_SENSITIVE_TEXT_RE.search(text or ""))


def get_safe_clipboard_text(max_chars: int = 2500) -> tuple[bool, str, str]:
    """Read plain text from Windows clipboard while filtering secrets/credentials."""
    try:
        import pyperclip
        raw = pyperclip.paste()
    except Exception as exc:
        return False, "", f"Could not access clipboard: {exc}"

    text = (raw or "").strip()
    if not text:
        return False, "", "Your clipboard is empty."
    if is_sensitive_text(text):
        return False, "", "Clipboard looks like it contains a password, token, or sensitive secret — I won't read it."
    return True, text[:max_chars], ""


def capture_screen_for_vision() -> tuple[bool, bytes, str]:
    """Capture screen in-memory (zero disk writes) ONLY when active window is non-sensitive."""
    title = _active_window_title()
    if _SENSITIVE_WINDOW_RE.search(title):
        return False, b"", "For your security, I won't capture screens showing password managers, private browsing, banks, or credential files."

    try:
        from PIL import Image, ImageGrab
        img = ImageGrab.grab()
        max_w = 1440
        if img.width > max_w:
            ratio = max_w / float(img.width)
            img = img.resize((max_w, max(1, int(img.height * ratio))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return True, buf.getvalue(), title or "Desktop"
    except Exception as exc:
        return False, b"", f"Could not capture screen: {exc}"


# --- Windows UIAutomation Chrome Tab Helpers ---


def _chrome_tab_items_uia() -> tuple[Any, Any, list[dict[str, Any]]]:
    """Inspect Chrome open tab titles via Windows UIAutomation without flipping tabs."""
    import comtypes.client
    import pygetwindow as gw

    chrome_wins = [w for w in gw.getAllWindows() if "google chrome" in (w.title or "").lower()]
    if not chrome_wins:
        return None, None, []

    win = chrome_wins[0]
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as UIA
    uia = comtypes.client.CreateObject(UIA.CUIAutomation)
    uia_iface = uia.QueryInterface(UIA.IUIAutomation)
    root = uia_iface.ElementFromHandle(win._hWnd)
    cond = uia_iface.CreatePropertyCondition(UIA.UIA_ControlTypePropertyId, UIA.UIA_TabItemControlTypeId)
    found = root.FindAll(UIA.TreeScope_Descendants, cond)
    tabs = []
    for i in range(found.Length):
        el = found.GetElement(i)
        name = (el.CurrentName or "").strip()
        if name:
            tabs.append({"index": i, "title": name, "element": el})
    return (win, uia_iface, tabs) if tabs else (win, uia_iface, [])


def list_chrome_tabs() -> dict[str, Any]:
    """Return open Google Chrome tab titles safely (redacting sensitive titles)."""
    try:
        win, _uia, tabs = _chrome_tab_items_uia()
    except Exception as exc:
        return {"error": f"UIA tab listing unavailable: {exc}"}

    if win is None:
        return {"status": "not_running", "message": "Google Chrome is not open."}
    if not tabs:
        return {"status": "empty", "tabs": [], "message": "Could not inspect Chrome tabs."}

    clean_titles = [
        "[Protected Tab]" if _SENSITIVE_WINDOW_RE.search(t["title"]) else t["title"][:80]
        for t in tabs
    ]
    return {"status": "ok", "tabs": clean_titles, "count": len(clean_titles)}


def close_chrome_tab_uia(tab_query: str) -> dict[str, Any]:
    """Focus Chrome tab via UIAutomation SelectionItemPattern and close cleanly with Ctrl+W."""
    import pyautogui

    needle = (tab_query or "").strip().lower()
    win, _uia, tabs = _chrome_tab_items_uia()
    if win is None:
        return {"status": "not_running", "message": "Google Chrome is not open."}
    if not tabs:
        raise RuntimeError("No UIA tabs found")

    from comtypes.gen import UIAutomationClient as UIA
    matched = next((t for t in tabs if needle in t["title"].lower()), None)
    if not matched:
        return {"status": "not_found", "message": f"No Google Chrome tab matched '{tab_query}'."}

    if win.isMinimized:
        win.restore()
    win.activate()
    time.sleep(0.08)

    sel = matched["element"].GetCurrentPattern(UIA.UIA_SelectionItemPatternId).QueryInterface(
        UIA.IUIAutomationSelectionItemPattern
    )
    sel.Select()
    time.sleep(0.08)
    pyautogui.hotkey("ctrl", "w")
    return {"status": "closed_tab", "matched_query": tab_query, "tab_title": matched["title"][:70]}


# --- Safe User Routine Macros ---


DEFAULT_ROUTINES: dict[str, list[dict[str, Any]]] = {
    "coding mode": [
        {"tool": "open_app", "args": {"app_name": "vscode"}},
        {"tool": "open_app", "args": {"app_name": "terminal"}},
    ],
    "study mode": [
        {"tool": "window_action", "args": {"action": "show_desktop"}},
        {"tool": "open_app", "args": {"app_name": "notepad"}},
        {"tool": "set_timer", "args": {"duration_text": "25 minutes", "label": "Study focus"}},
    ],
    "chill mode": [
        {"tool": "open_app", "args": {"app_name": "spotify"}},
        {"tool": "media_volume_control", "args": {"action": "play_pause"}},
    ],
}


def routines_file_path() -> str:
    if getattr(config, "DATA_DIR", None):
        return os.path.join(config.DATA_DIR, "routines.json")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "routines.json")


def load_routines() -> dict[str, list[dict[str, Any]]]:
    path = routines_file_path()
    routines = dict(DEFAULT_ROUTINES)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                custom = json.load(f)
            if isinstance(custom, dict):
                for k, v in custom.items():
                    if isinstance(k, str) and isinstance(v, list):
                        routines[k.strip().lower()] = v
        except Exception:
            pass
    return routines


# --- Quick Voice Notes & Diagnostics (Stored under DATA_DIR / D:\AlfredData) ---


def notes_file_path() -> str:
    if getattr(config, "DATA_DIR", None):
        return os.path.join(config.DATA_DIR, "notes.md")
    if os.name == "nt" and os.path.isdir("D:\\"):
        d = r"D:\AlfredData"
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "notes.md")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "notes.md")


def save_quick_note(text: str) -> dict[str, Any]:
    """Save a timestamped non-secret voice/text note into notes.md."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return {"error": "Note text cannot be empty."}
    if is_sensitive_text(cleaned):
        return {
            "error": "Not allowed to store passwords, keys, OTPs, or secrets in notes.",
            "blocked_inspect": True,
        }
    path = notes_file_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ts = time.strftime("%Y-%m-%d %H:%M")
    line = f"- [{ts}] {cleaned}\n"
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
        return {"status": "saved", "note": cleaned, "path": path}
    except Exception as exc:
        return {"error": f"Could not save note: {exc}"}


def list_quick_notes(limit: int = 10) -> dict[str, Any]:
    """Return recent saved quick notes without reading secrets."""
    path = notes_file_path()
    if not os.path.isfile(path):
        return {"notes": [], "count": 0, "path": path}
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = [ln.strip()[2:].strip() for ln in f.readlines() if ln.strip().startswith("- ") and not is_sensitive_text(ln)]
        recent = lines[-max(1, min(30, int(limit))):]
        return {"notes": recent, "count": len(lines), "path": path}
    except Exception as exc:
        return {"error": f"Could not read notes: {exc}"}


def get_network_status() -> dict[str, Any]:
    """Check local LAN/Wi-Fi IP address and internet connectivity without shell calls."""
    import socket

    local_ip = "unavailable"
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(1.0)
        sock.connect(("8.8.8.8", 80))
        local_ip = sock.getsockname()[0]
        sock.close()
    except Exception:
        try:
            local_ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            pass

    online = False
    try:
        conn = socket.create_connection(("1.1.1.1", 443), timeout=1.5)
        conn.close()
        online = True
    except Exception:
        online = False

    return {"online": online, "local_ip": local_ip}
