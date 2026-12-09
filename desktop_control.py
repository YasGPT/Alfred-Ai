"""Safe Windows UI Automation, in-app interaction, and project workspace tools.

Gives Alfred full practical control inside permitted desktop apps and workspace
folders while enforcing hard privacy/security walls:
- Zero access to passwords, credentials, keys, .env, or browser search histories.
- Zero destructive file deletion, disk formatting, or system security edits.
- Read-only / additive project operations under allowed user roots only.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime
import os
import re
import subprocess
import time
from typing import Any

import config
import jarvis_features

ALLOWED_PROJECT_EXTENSIONS = {
    ".md", ".txt", ".json", ".html", ".css", ".js", ".ts", ".tsx", ".jsx",
    ".py", ".yaml", ".yml", ".csv",
}

_SENSITIVE_WINDOW_RE = re.compile(
    r"(?:password|bitwarden|1password|lastpass|keepass|keychain|credential|"
    r"authenticator|bank|myaccount\.google\.com|\.env\b|private\s+browsing|"
    r"incognito|inprivate|browsing\s+history|chrome://history|edge://history|"
    r"myactivity\.google\.com|^\s*history\s*[-–|])",
    re.IGNORECASE,
)

_BLOCKED_CLICK_RE = re.compile(
    r"\b(?:delete\s+account|delete\s+file|permanently\s+delete|remove\s+account|"
    r"clear\s+browsing|clear\s+history|reset\s+password|change\s+password|"
    r"saved\s+passwords?|uninstall|format\s+drive|disable\s+firewall|"
    r"turn\s+off\s+defender|empty\s+recycle\s+bin)\b",
    re.IGNORECASE,
)

_BLOCKED_SHORTCUTS = {
    ("ctrl", "shift", "del"),
    ("ctrl", "shift", "delete"),
    ("ctrl", "alt", "del"),
    ("ctrl", "alt", "delete"),
    ("win", "r"),
    ("alt", "f4"),
}

_IDE_EXECUTABLES: dict[str, tuple[str, list[str]]] = {
    "antigravity": (
        "Antigravity IDE",
        [
            r"%LocalAppData%\Programs\Antigravity IDE\Antigravity IDE.exe",
            r"%LocalAppData%\Programs\Antigravity IDE\bin\antigravity-ide.cmd",
        ],
    ),
    "antigravity ide": (
        "Antigravity IDE",
        [
            r"%LocalAppData%\Programs\Antigravity IDE\Antigravity IDE.exe",
            r"%LocalAppData%\Programs\Antigravity IDE\bin\antigravity-ide.cmd",
        ],
    ),
    "cursor": (
        "Cursor",
        [
            r"%LocalAppData%\Programs\cursor\Cursor.exe",
            "cursor.exe",
        ],
    ),
    "vscode": (
        "VS Code",
        [
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            "code.cmd",
            "code.exe",
        ],
    ),
    "vs code": (
        "VS Code",
        [
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            "code.cmd",
            "code.exe",
        ],
    ),
    "code": (
        "VS Code",
        [
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            "code.cmd",
            "code.exe",
        ],
    ),
}

_INTERACTIVE_UIA_TYPES = {
    50000: "Button",
    50002: "CheckBox",
    50003: "ComboBox",
    50004: "Edit",
    50005: "Hyperlink",
    50007: "ListItem",
    50009: "Menu",
    50011: "MenuItem",
    50015: "Slider",
    50019: "TabItem",
    50020: "Text",
    50024: "TreeItem",
    50030: "Document",
}


def resolve_user_path(raw_path: str, *, default_base: str = "Desktop") -> tuple[bool, str, str]:
    """Translate user-friendly folder/file names ('desktop/YasPortfolio') into safe canonical paths."""
    import tools

    if not raw_path or not isinstance(raw_path, str):
        return False, "", "Path must not be empty."

    cleaned = raw_path.strip().strip('"').strip("'")
    if not cleaned:
        return False, "", "Path must not be empty."

    low = cleaned.lower().replace("/", "\\")
    home = os.path.expanduser("~")
    prefixes = {
        "desktop": os.path.join(home, "Desktop"),
        "documents": os.path.join(home, "Documents"),
        "downloads": os.path.join(home, "Downloads"),
        "pictures": os.path.join(home, "Pictures"),
        "projects": r"D:\Projects" if os.path.isdir(r"D:\Projects") else os.path.join(home, "Projects"),
    }

    candidate = cleaned
    for prefix, real_base in prefixes.items():
        if low == prefix:
            candidate = real_base
            break
        if low.startswith(prefix + "\\"):
            rest = cleaned[len(prefix) + 1:].lstrip("\\/")
            candidate = os.path.join(real_base, rest)
            break
    else:
        if not os.path.isabs(os.path.expanduser(cleaned)) and "\\" not in cleaned and "/" not in cleaned and ":" not in cleaned:
            candidate = os.path.join(home, default_base, cleaned)

    return tools.is_safe_path(candidate)


def is_sensitive_window_title(title: str | None) -> bool:
    return bool(title and _SENSITIVE_WINDOW_RE.search(title))


def _clean_title(title: str | None) -> str:
    if not title:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[\u200b\u200c\u200d\ufeff]", "", title)).strip()


def _find_window(window_query: str | None = None, wait_seconds: float = 0.0):
    """Locate a matching non-sensitive pygetwindow Window, polling up to `wait_seconds`."""
    import pygetwindow as gw
    import tools

    needle = (window_query or "").strip().lower()
    deadline = time.monotonic() + max(0.0, min(4.0, float(wait_seconds)))

    while True:
        wins = gw.getAllWindows()
        if needle:
            matches = [
                w for w in wins
                if _clean_title(getattr(w, "title", "")) and tools._window_matches_app(w, needle)
            ]
            if matches:
                return matches[0]
        else:
            try:
                active = gw.getActiveWindow()
                if active and _clean_title(getattr(active, "title", "")):
                    return active
            except Exception:
                pass
            named = [w for w in wins if _clean_title(getattr(w, "title", ""))]
            if named:
                return named[0]

        if time.monotonic() >= deadline:
            return None
        time.sleep(0.2)


def _focus_window(window_query: str | None = None, wait_seconds: float = 0.0) -> tuple[bool, int, str, str]:
    """Focus the requested (or active) window cleanly, blocking sensitive windows.

    Returns (ok, hwnd, window_title, error_message).
    """
    try:
        win = _find_window(window_query, wait_seconds=wait_seconds)
    except Exception as exc:
        return False, 0, "", f"Window lookup failed: {exc}"

    if win is None:
        if window_query:
            return False, 0, "", f"Could not find an open window matching '{window_query}'."
        return False, 0, "", "No active window found."

    title = (win.title or "").strip()
    if is_sensitive_window_title(title):
        return False, 0, title, "Blocked: cannot inspect or control password, account, banking, or browsing history windows."

    hwnd = int(getattr(win, "_hWnd", 0) or 0)
    try:
        if getattr(win, "isMinimized", False):
            win.restore()
            time.sleep(0.15)
        try:
            win.activate()
        except Exception:
            if hwnd:
                import ctypes
                user32 = ctypes.windll.user32
                user32.ShowWindow(hwnd, 9)
                user32.SetForegroundWindow(hwnd)
        time.sleep(0.08)
    except Exception:
        pass

    return True, hwnd, title, ""


def _get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if not hwnd:
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt

        rect = wt.RECT()
        if ctypes.windll.user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
            if rect.right > rect.left and rect.bottom > rect.top:
                return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    except Exception:
        pass
    return None


def _control_center(item: dict[str, Any]) -> tuple[int, int] | None:
    rect = item.get("rect")
    if rect is None:
        return None
    try:
        left, top, right, bottom = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
        if right > left and bottom > top:
            return (left + right) // 2, (top + bottom) // 2
    except Exception:
        pass
    return None


def _uia_root():
    import comtypes.client

    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as uia

    client = comtypes.client.CreateObject(
        "{ff48dba4-60ef-4201-aa87-54103eef594e}",
        interface=uia.IUIAutomation,
    )
    return client, client.ControlViewWalker


def _iter_window_controls(
    hwnd: int,
    max_elements: int = 160,
    max_depth: int = 20,
    max_time: float = 1.4,
    early_match: str | None = None,
) -> list[dict[str, Any]]:
    """Breadth-first scan of interactive UIA controls inside `hwnd`, skipping password fields."""
    if not hwnd:
        return []
    client, walker = _uia_root()
    root = client.ElementFromHandle(hwnd)
    if root is None:
        return []

    interactive_priority = {50000, 50002, 50003, 50004, 50005, 50007, 50009, 50011, 50015, 50019, 50024, 50030}
    started = time.perf_counter()
    results: list[dict[str, Any]] = []
    queue: deque[tuple[Any, int]] = deque([(root, 0)])
    exact_needle = (early_match or "").strip().lower()

    while queue and len(results) < max_elements:
        if time.perf_counter() - started >= max_time:
            break
        el, depth = queue.popleft()
        try:
            if getattr(el, "CurrentIsPassword", 0):
                continue
            ctype = int(getattr(el, "CurrentControlType", 0) or 0)
            name = (getattr(el, "CurrentName", "") or "").strip()
            if not name:
                name = (getattr(el, "CurrentHelpText", "") or "").strip()
            aid = (getattr(el, "CurrentAutomationId", "") or "").strip()
            rect = getattr(el, "CurrentBoundingRectangle", None)
        except Exception:
            continue

        if depth > 0 and (name or aid) and ctype in interactive_priority:
            item = {
                "name": name[:120],
                "type": _INTERACTIVE_UIA_TYPES.get(ctype, "Control"),
                "control_type_id": ctype,
                "automation_id": aid[:80],
                "rect": rect,
                "element": el,
            }
            results.append(item)
            if exact_needle and ctype in (50000, 50004, 50007, 50019) and name.lower() == exact_needle:
                break

        if depth >= max_depth:
            continue
        try:
            child = walker.GetFirstChildElement(el)
            while child is not None:
                queue.append((child, depth + 1))
                child = walker.GetNextSiblingElement(child)
        except Exception:
            continue

    return results


def inspect_window_ui(window_query: str | None = None, filter_query: str | None = None) -> dict[str, Any]:
    """List visible interactive UI controls (links, buttons, search boxes, tabs, list items) inside a window."""
    ok, hwnd, title, err = _focus_window(window_query, wait_seconds=0.8 if window_query else 0.0)
    if not ok:
        if is_sensitive_window_title(title) or "blocked:" in err.lower():
            return {"error": err, "blocked_inspect": True}
        return {"error": err}

    try:
        controls = _iter_window_controls(hwnd)
    except Exception as exc:
        return {"error": f"UI inspection failed: {exc}"}

    # Prioritize interactive links, buttons, and inputs ahead of passive Text labels
    priority_types = {"Hyperlink", "Button", "Edit", "ComboBox", "TabItem", "MenuItem", "ListItem", "CheckBox"}
    ordered = sorted(controls, key=lambda c: (0 if c["type"] in priority_types else 1))
    needle = (filter_query or "").strip().lower()

    formatted = []
    seen = set()
    for c in ordered:
        label = (c["name"] or c["automation_id"] or "").strip()
        if not label:
            continue
        if needle and needle not in label.lower() and needle not in c["type"].lower():
            continue
        key = (c["type"], label.lower())
        if key in seen:
            continue
        seen.add(key)
        formatted.append({"type": c["type"], "name": label[:120]})
        if len(formatted) >= 60:
            break

    return {"window": title, "controls": formatted, "count": len(formatted)}


def _click_uia_match(match: dict[str, Any]) -> bool:
    el = match.get("element")
    if el is not None:
        # 1. Clean UIA InvokePattern (10000) or SelectionItemPattern (10010)
        for pat_id, method in ((10000, "Invoke"), (10010, "Select")):
            try:
                pat = el.GetCurrentPattern(pat_id)
                if pat is not None and hasattr(pat, method):
                    getattr(pat, method)()
                    return True
            except Exception:
                pass
        # 2. Bounding rectangle center click
        rect = match.get("rect")
        if rect is not None:
            try:
                cx = (int(rect.left) + int(rect.right)) // 2
                cy = (int(rect.top) + int(rect.bottom)) // 2
                if int(rect.right) > int(rect.left) and int(rect.bottom) > int(rect.top) and cx >= 0 and cy >= 0:
                    import pyautogui
                    pyautogui.click(cx, cy)
                    return True
            except Exception:
                pass
        try:
            el.SetFocus()
            return True
        except Exception:
            pass
    return False


def _score_control(target: str, item: dict[str, Any]) -> int:
    name_low = (item.get("name") or "").lower()
    aid_low = (item.get("automation_id") or "").lower()
    if not name_low and not aid_low:
        return 0
    score = 0
    if name_low == target or aid_low == target:
        score = 100
    elif name_low.startswith(target):
        score = 80
    elif re.search(rf"\b{re.escape(target)}\b", name_low):
        score = 70
    elif target in name_low or target in aid_low:
        score = 50
    if score and item.get("type") in {"Button", "Edit", "ListItem", "TabItem", "MenuItem", "Hyperlink", "ComboBox"}:
        score += 10
    return score


def click_ui_element(element_name: str, window_query: str | None = None, wait_seconds: float = 1.5) -> dict[str, Any]:
    """Find and click a UI control inside a non-sensitive window using Windows UIAutomation."""
    target = (element_name or "").strip()
    if not target:
        return {"error": "Element name is required."}
    if _BLOCKED_CLICK_RE.search(target):
        return {"error": f"Clicking '{element_name}' is blocked for account and system safety.", "blocked_inspect": True}

    ok, hwnd, title, err = _focus_window(window_query, wait_seconds=wait_seconds if window_query else 0.0)
    if not ok:
        if is_sensitive_window_title(title) or "blocked:" in err.lower():
            return {"error": err, "blocked_inspect": True}
        return {"error": err}

    try:
        controls = _iter_window_controls(hwnd)
    except Exception as exc:
        return {"error": f"UI control scan failed: {exc}"}

    low = target.lower()
    if low in ("x", "x button", "close popup", "close button"):
        low_candidates = ["close", "dismiss", "x"]
    else:
        low_candidates = [low]

    best_item = None
    best_score = 0
    for c in controls:
        for cand in low_candidates:
            sc = _score_control(cand, c)
            if sc > best_score:
                best_score = sc
                best_item = c

    if best_item and _click_uia_match(best_item):
        return {
            "status": "clicked",
            "window": title,
            "element": best_item["name"] or best_item["automation_id"],
            "type": best_item["type"],
        }

    visible = [c["name"] for c in controls if c["name"]][:12]
    return {
        "error": f"Could not find UI element '{element_name}' in '{title}'.",
        "visible_controls": visible,
    }


def _normalize_hotkey(shortcut: str | list[str]) -> list[str]:
    if isinstance(shortcut, str):
        parts = [p.strip().lower() for p in re.split(r"[+, ]+", shortcut) if p.strip()]
    else:
        parts = [str(p).strip().lower() for p in shortcut if str(p).strip()]
    alias = {"control": "ctrl", "windows": "win", "return": "enter", "esc": "escape"}
    return [alias.get(p, p) for p in parts]


def app_hotkey(keys: str | list[str], window_query: str | None = None, wait_seconds: float = 1.5) -> dict[str, Any]:
    """Send a safe keyboard shortcut inside a focused application window."""
    norm = _normalize_hotkey(keys)
    if not norm:
        return {"error": "At least one key is required."}
    if tuple(norm) in _BLOCKED_SHORTCUTS:
        return {"error": f"Shortcut '{'+'.join(norm)}' is blocked for safety."}

    if window_query:
        ok, _hwnd, title, err = _focus_window(window_query, wait_seconds=wait_seconds)
        if not ok:
            return {"error": err}
    else:
        ok, _hwnd, title, err = _focus_window(None, wait_seconds=0.0)
        if not ok:
            return {"error": err}

    try:
        import pyautogui
        pyautogui.hotkey(*norm)
        time.sleep(0.15)
        return {"status": "ok", "window": title, "keys": "+".join(norm)}
    except Exception as exc:
        return {"error": f"Keyboard shortcut failed: {exc}"}


def _paste_text_into_focused(text: str) -> None:
    import pyautogui

    copied = False
    try:
        import pyperclip
        pyperclip.copy(text)
        copied = True
    except Exception:
        pass
    if not copied:
        try:
            import win32clipboard
            import win32con

            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
                copied = True
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            copied = False

    if copied:
        time.sleep(0.06)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.10)
    else:
        pyautogui.write(text, interval=0.008)


def _is_ide_title(title_or_query: str) -> bool:
    low = (title_or_query or "").lower()
    return any(k in low for k in ("antigravity", "cursor", "visual studio code", "vscode"))


def type_into_app(
    text: str,
    window_query: str | None = None,
    field_hint: str | None = None,
    shortcut: str | None = None,
    press_enter: bool = False,
    wait_seconds: float = 2.5,
) -> dict[str, Any]:
    """Focus a window (optionally click a UI input or press a shortcut) and enter text cleanly."""
    if not text or not isinstance(text, str):
        return {"error": "Text to type is required."}
    if jarvis_features.is_sensitive_text(text):
        return {"error": "Blocked: cannot type passwords, OTPs, PINs, or API keys.", "blocked_inspect": True}

    win_low = (window_query or "").lower()
    hint_low = (field_hint or "").lower()
    if press_enter and not field_hint and not shortcut and any(app in win_low for app in ("whatsapp", "telegram", "discord")):
        return {
            "error": (
                f"Specify field_hint='Search' to search inside {window_query} (or field_hint='Type a message' to send), "
                "so text is never accidentally sent as a chat message."
            )
        }

    ok, hwnd, title, err = _focus_window(window_query, wait_seconds=wait_seconds if window_query else 0.0)
    if not ok:
        if is_sensitive_window_title(title) or "blocked:" in err.lower():
            return {"error": err, "blocked_inspect": True}
        return {"error": err}

    focused_via = "window"
    inferred_shortcut = shortcut
    if field_hint and not inferred_shortcut:
        if "search" in hint_low:
            inferred_shortcut = "ctrl+f"
        elif (_is_ide_title(win_low) or _is_ide_title(title)) and any(k in hint_low for k in ("chat", "agent", "ask", "prompt", "composer", "message")):
            inferred_shortcut = "ctrl+l"

    if field_hint:
        clicked = click_ui_element(field_hint, window_query=title, wait_seconds=0.3)
        if "status" in clicked:
            focused_via = f"element:{clicked['element']}"
            time.sleep(0.12)
        elif inferred_shortcut:
            hk = app_hotkey(inferred_shortcut, window_query=title, wait_seconds=0.2)
            if "error" in hk:
                return hk
            focused_via = f"shortcut:{hk['keys']}"
            time.sleep(0.25)
        else:
            return {
                "error": f"Could not find or focus '{field_hint}' inside '{title}', so I did not type to avoid typing into the wrong field."
            }
    elif shortcut:
        hk = app_hotkey(shortcut, window_query=title, wait_seconds=0.2)
        if "error" in hk:
            return hk
        focused_via = f"shortcut:{hk['keys']}"
        time.sleep(0.20)

    try:
        import pyautogui
        if (field_hint and "search" in hint_low) or focused_via == "shortcut:ctrl+f":
            pyautogui.hotkey("ctrl", "a")
            time.sleep(0.05)
            pyautogui.press("backspace")
            time.sleep(0.05)
        _paste_text_into_focused(text)
        if press_enter:
            time.sleep(0.22)
            pyautogui.press("enter")
        return {
            "status": "typed",
            "window": title,
            "focused_via": focused_via,
            "submitted": bool(press_enter),
            "chars": len(text),
        }
    except Exception as exc:
        return {"error": f"Typing into '{title}' failed: {exc}"}


def _pick_best_uia_item(controls: list[dict[str, Any]], query: str) -> tuple[dict[str, Any] | None, int]:
    best_item = None
    best_score = 0
    low = query.strip().lower()
    for c in controls:
        sc = _score_control(low, c)
        if sc > best_score:
            best_score = sc
            best_item = c
    return best_item, best_score


def whatsapp_action(
    contact: str,
    message: str = "",
    action: str = "send_message",
) -> dict[str, Any]:
    """Open WhatsApp Desktop, locate a contact/phone chat, and send a message or start a voice/video call."""
    from urllib.parse import quote

    raw_contact = (contact or "").strip()
    if not raw_contact:
        return {"error": "Contact name or phone number is required."}
    if message and jarvis_features.is_sensitive_text(message):
        return {"error": "Blocked: cannot send passwords, OTPs, PINs, or API keys on WhatsApp.", "blocked_inspect": True}

    act = re.sub(r"[\s-]+", "_", (action or "send_message").strip().lower())
    alias = {
        "send": "send_message",
        "message": "send_message",
        "text": "send_message",
        "chat": "send_message",
        "call": "voice_call",
        "audio_call": "voice_call",
        "voice": "voice_call",
        "video": "video_call",
        "open": "open_chat",
    }
    act = alias.get(act, act)
    if act not in ("send_message", "voice_call", "video_call", "open_chat"):
        return {"error": f"Unsupported WhatsApp action '{action}'. Use send_message, voice_call, video_call, or open_chat."}
    if act == "send_message" and not (message and message.strip()):
        return {"error": "Message text is required to send a WhatsApp message."}

    # Clean numeric phone number deep link fast path for send_message
    if act == "send_message" and re.fullmatch(r"\+?\d[\d\s()-]{6,18}", raw_contact):
        digits = re.sub(r"\D", "", raw_contact)
        if len(digits) >= 7:
            try:
                uri = f"whatsapp://send?phone={digits}&text={quote(message.strip())}"
                os.startfile(uri)
                time.sleep(0.95)
                ok, _hwnd, title, _err = _focus_window("WhatsApp", wait_seconds=2.5)
                if ok:
                    import pyautogui
                    time.sleep(0.20)
                    pyautogui.press("enter")
                    return {
                        "status": "sent",
                        "window": title,
                        "contact": raw_contact,
                        "method": "phone_uri",
                        "chars": len(message.strip()),
                    }
            except Exception:
                pass

    ok, hwnd, title, err = _focus_window("WhatsApp", wait_seconds=0.8)
    if not ok:
        try:
            os.startfile("whatsapp:")
        except Exception:
            import tools
            tools.open_app("whatsapp")
        ok, hwnd, title, err = _focus_window("WhatsApp", wait_seconds=4.5)
        if not ok:
            return {"error": err or "Could not open WhatsApp Desktop window."}

    rect = _get_window_rect(hwnd)
    left, top, right, bottom = rect if rect else (0, 0, 1200, 800)
    win_w = max(400, right - left)
    win_h = max(300, bottom - top)

    import pyautogui
    try:
        pyautogui.press("escape")
        time.sleep(0.08)
    except Exception:
        pass

    controls = _iter_window_controls(hwnd)
    search_candidates = [
        c for c in controls
        if "search" in (c.get("name") or "").lower() or "search" in (c.get("automation_id") or "").lower()
    ]
    search_el, _ = _pick_best_uia_item(search_candidates, "search")
    if search_el and _click_uia_match(search_el):
        time.sleep(0.10)
    else:
        hk = app_hotkey("ctrl+f", window_query=title, wait_seconds=0.2)
        if "error" in hk:
            return hk
        time.sleep(0.12)

    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.05)
    pyautogui.press("backspace")
    time.sleep(0.05)
    _paste_text_into_focused(raw_contact)
    time.sleep(0.85)

    after_search = _iter_window_controls(hwnd)
    chat_rows = []
    for c in after_search:
        if c.get("type") not in ("ListItem", "Button", "Text", "MenuItem"):
            continue
        cname = (c.get("name") or "").strip().lower()
        if not cname or "search" in cname or cname in ("chats", "calls", "status", "channels", "settings"):
            continue
        ctr = _control_center(c)
        if ctr and ctr[0] < left + 78:  # skip far-left navigation rail icons
            continue
        chat_rows.append(c)

    best_chat, chat_score = _pick_best_uia_item(chat_rows, raw_contact)
    if best_chat and chat_score >= 50 and _click_uia_match(best_chat):
        time.sleep(0.35)
    else:
        pyautogui.press("down")
        time.sleep(0.14)
        pyautogui.press("enter")
        time.sleep(0.40)

    if act == "open_chat":
        return {"status": "opened_chat", "window": title, "contact": raw_contact}

    chat_controls = _iter_window_controls(hwnd)
    if act == "send_message":
        composer_candidates = []
        for c in chat_controls:
            if c.get("type") not in ("Edit", "Document", "Control"):
                continue
            cname = (c.get("name") or "").lower()
            aid = (c.get("automation_id") or "").lower()
            if "search" in cname or "search" in aid:
                continue
            ctr = _control_center(c)
            if ctr and (ctr[1] < top + int(win_h * 0.45) or ctr[0] < left + int(win_w * 0.25)):
                continue
            composer_candidates.append(c)

        msg_box, _ = _pick_best_uia_item(composer_candidates, "type a message")
        if msg_box is None and composer_candidates:
            msg_box = composer_candidates[0]

        if msg_box and _click_uia_match(msg_box):
            time.sleep(0.10)
        elif rect is not None:
            pyautogui.click(left + int(win_w * 0.62), bottom - 46)
            time.sleep(0.14)

        clean_msg = message.strip()
        _paste_text_into_focused(clean_msg)
        time.sleep(0.22)
        pyautogui.press("enter")
        return {
            "status": "sent",
            "window": title,
            "contact": raw_contact,
            "chars": len(clean_msg),
        }

    # Voice or Video call: only click top-right header call button (never sidebar 'Calls' tab)
    call_needles = ("voice call", "audio call", "call") if act == "voice_call" else ("video call",)
    call_candidates = []
    for c in chat_controls:
        if c.get("type") != "Button":
            continue
        ctr = _control_center(c)
        if ctr and (ctr[0] < left + int(win_w * 0.32) or ctr[1] > top + 190):
            continue
        cname = (c.get("name") or "").lower()
        if cname == "calls":
            continue
        if any(n in cname for n in call_needles):
            call_candidates.append(c)

    best_call = None
    best_call_score = 0
    for n in call_needles:
        item, sc = _pick_best_uia_item(call_candidates, n)
        if sc > best_call_score:
            best_call_score = sc
            best_call = item

    if best_call and _click_uia_match(best_call):
        return {
            "status": f"started_{act}",
            "window": title,
            "contact": raw_contact,
            "button": best_call.get("name") or act,
        }

    visible = [c.get("name") for c in chat_controls if c.get("name")][:15]
    return {
        "error": f"Opened '{raw_contact}' in WhatsApp, but couldn't locate the '{act.replace('_', ' ')}' button.",
        "visible_controls": visible,
    }


def _find_ide_chat_input(controls: list[dict[str, Any]], rect: tuple[int, int, int, int] | None) -> dict[str, Any] | None:
    """Locate the Agent/Chat input control inside Antigravity, Cursor, or VS Code."""
    left, top, right, bottom = rect if rect else (0, 0, 1280, 760)
    win_w = max(400, right - left)
    win_h = max(300, bottom - top)
    keywords = ("ask anything", "ask alfred", "agent", "chat", "composer", "prompt", "send a message", "message")
    best = None
    best_sc = 0
    for c in controls:
        if c.get("type") not in ("Edit", "Document"):
            continue
        label = f"{c.get('name') or ''} {c.get('automation_id') or ''}".lower()
        sc = 0
        for kw in keywords:
            if kw in label:
                sc = max(sc, 90 if kw in ("ask anything", "agent", "chat", "composer") else 75)
        ctr = _control_center(c)
        if ctr and ctr[0] >= left + int(win_w * 0.50) and ctr[1] >= top + int(win_h * 0.45):
            sc += 25
        if sc > best_sc:
            best_sc = sc
            best = c
    return best


def send_to_ide_agent(
    message: str,
    ide: str = "antigravity",
    submit: bool = True,
) -> dict[str, Any]:
    """Open/focus Antigravity/Cursor/VS Code, focus its AI Agent chat box, paste message, and optionally send."""
    clean_msg = (message or "").strip()
    if not clean_msg:
        return {"error": "Message text is required."}
    if jarvis_features.is_sensitive_text(clean_msg):
        return {"error": "Blocked: cannot send secrets, passwords, OTPs, or API keys to IDE chat.", "blocked_inspect": True}

    ide_key = re.sub(r"\s+", " ", (ide or "antigravity").strip().lower())
    label = _IDE_EXECUTABLES.get(ide_key, ("Antigravity IDE", []))[0]
    ok, hwnd, title, err = _focus_window(ide_key, wait_seconds=0.8)
    launched_fresh = False
    if not ok:
        resolved = _resolve_ide_exe(ide_key)
        if resolved:
            label, exe = resolved
            try:
                subprocess.Popen([exe], shell=False)
                launched_fresh = True
            except Exception as exc:
                return {"error": f"Failed to launch {label}: {exc}"}
        else:
            import tools
            open_res = tools.open_app(ide_key)
            if "error" in open_res:
                return open_res
            launched_fresh = True
        ok, hwnd, title, err = _focus_window(ide_key, wait_seconds=4.5)
        if not ok:
            return {"error": err or f"Launched {label}, but window did not become focusable in time."}

    rect = _get_window_rect(hwnd)
    controls = _iter_window_controls(hwnd)
    chat_input = _find_ide_chat_input(controls, rect)
    focused_via = ""

    if chat_input and _click_uia_match(chat_input):
        focused_via = f"uia:{chat_input.get('name') or chat_input.get('type')}"
        time.sleep(0.15)
    else:
        hk = app_hotkey("ctrl+l", window_query=title, wait_seconds=0.25)
        if "error" in hk:
            return hk
        focused_via = "shortcut:ctrl+l"
        time.sleep(0.45 if launched_fresh else 0.35)
        retry_controls = _iter_window_controls(hwnd)
        retry_input = _find_ide_chat_input(retry_controls, rect)
        if retry_input and _click_uia_match(retry_input):
            focused_via = f"ctrl+l+uia:{retry_input.get('name') or retry_input.get('type')}"
            time.sleep(0.12)

    try:
        import pyautogui
        _paste_text_into_focused(clean_msg)
        if submit:
            time.sleep(0.25)
            pyautogui.press("enter")
        return {
            "status": "sent_to_agent",
            "ide": label,
            "window": title,
            "focused_via": focused_via,
            "submitted": bool(submit),
            "chars": len(clean_msg),
        }
    except Exception as exc:
        return {"error": f"Failed typing into {label} Agent chat box: {exc}"}


def create_folder(folder_path: str) -> dict[str, Any]:
    """Safely create a directory inside allowed user roots (e.g. Desktop/YasPortfolio)."""
    safe, canonical, err = resolve_user_path(folder_path, default_base="Desktop")
    if not safe:
        return {"error": err}
    try:
        os.makedirs(canonical, exist_ok=True)
        return {"status": "created", "path": canonical}
    except Exception as exc:
        return {"error": f"Could not create folder: {exc}"}


def create_project_file(file_path: str, content: str, overwrite: bool = False) -> dict[str, Any]:
    """Safely create a non-secret text/code/markdown file inside an allowed workspace path."""
    import tools

    safe, canonical, err = resolve_user_path(file_path, default_base="Desktop")
    if not safe:
        return {"error": err}
    ext = os.path.splitext(canonical)[1].lower()
    if ext not in ALLOWED_PROJECT_EXTENSIONS:
        return {"error": f"File extension '{ext or '(none)'}' is not allowed for safety."}
    if tools.is_sensitive_filename(canonical) or jarvis_features.is_sensitive_text(content or ""):
        return {"error": "Refused to write sensitive credentials or secret contents."}
    if os.path.exists(canonical) and not overwrite:
        return {"error": f"File already exists at '{canonical}' (set overwrite=true to replace)."}

    try:
        parent = os.path.dirname(canonical)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(canonical, "w", encoding="utf-8") as f:
            f.write(content or "")
        return {"status": "written", "path": canonical, "bytes": len((content or "").encode("utf-8"))}
    except Exception as exc:
        return {"error": f"Could not write file: {exc}"}


def list_directory(folder_path: str) -> dict[str, Any]:
    """List non-hidden, non-sensitive files and folders inside a permitted directory."""
    import tools

    safe, canonical, err = resolve_user_path(folder_path, default_base="Desktop")
    if not safe:
        return {"error": err}
    if not os.path.isdir(canonical):
        return {"error": f"Folder does not exist: '{canonical}'"}

    items = []
    try:
        for name in sorted(os.listdir(canonical)):
            if name.startswith(".") and name.lower() not in {".gitignore"}:
                continue
            if name.lower() in tools.FORBIDDEN_NAME_PARTS or tools.is_sensitive_filename(name):
                continue
            full = os.path.join(canonical, name)
            is_dir = os.path.isdir(full)
            try:
                size_kb = None if is_dir else round(os.path.getsize(full) / 1024, 1)
            except OSError:
                size_kb = None
            items.append({"name": name, "type": "folder" if is_dir else "file", "size_kb": size_kb})
            if len(items) >= 40:
                break
        return {"path": canonical, "items": items, "count": len(items)}
    except Exception as exc:
        return {"error": f"Could not list directory: {exc}"}


def read_project_file(file_path: str, max_chars: int = 3500) -> dict[str, Any]:
    """Read a non-sensitive text/code/markdown file inside permitted workspace paths."""
    import tools

    safe, canonical, err = resolve_user_path(file_path, default_base="Desktop")
    if not safe:
        blocked = any(k in err.lower() for k in ("restricted", "credential", "security", "key"))
        return {"error": err, **({"blocked_inspect": True} if blocked else {})}
    if not os.path.isfile(canonical):
        return {"error": f"File does not exist: '{canonical}'"}
    if tools.is_sensitive_filename(canonical):
        return {"error": "Reading credential, secret, or browser history files is blocked.", "blocked_inspect": True}

    try:
        size = os.path.getsize(canonical)
        if size > 131072:
            return {"error": f"File too large ({size} bytes); inspect a smaller file or summarize."}
        with open(canonical, "r", encoding="utf-8", errors="replace") as f:
            text = f.read(max(200, min(6000, int(max_chars))))
    except Exception as exc:
        return {"error": f"Could not read file: {exc}"}

    if jarvis_features.is_sensitive_text(text):
        return {"error": "File appears to contain sensitive secrets or credentials and cannot be read.", "blocked_inspect": True}

    return {"path": canonical, "content": text, "truncated": size > len(text.encode("utf-8", errors="ignore"))}


def analyze_project_folder(folder_path: str) -> dict[str, Any]:
    """Analyze project structure, recent file changes, and README/progress notes cleanly."""
    import tools

    safe, canonical, err = resolve_user_path(folder_path, default_base="Desktop")
    if not safe:
        return {"error": err}
    if not os.path.isdir(canonical):
        return {"error": f"Project folder does not exist: '{canonical}'"}

    files_info: list[tuple[float, str, int]] = []
    report_candidates = []
    priority_names = {"readme.md", "progress.md", "report.md", "alfred_brief.md", "package.json", "task.md"}
    skip_dirs = {"node_modules", ".git", "__pycache__", ".venv", "venv", "build", "dist"}

    for root, dirs, files in os.walk(canonical):
        dirs[:] = [
            d for d in dirs
            if d.lower() not in skip_dirs and d.lower() not in tools.FORBIDDEN_NAME_PARTS and not d.startswith(".")
        ]
        for fname in files:
            if tools.is_sensitive_filename(fname):
                continue
            full = os.path.join(root, fname)
            rel = os.path.relpath(full, canonical)
            try:
                st = os.stat(full)
                files_info.append((st.st_mtime, rel, st.st_size))
            except OSError:
                continue
            if fname.lower() in priority_names or "report" in fname.lower() or "progress" in fname.lower():
                report_candidates.append(full)
            if len(files_info) >= 200:
                break
        if len(files_info) >= 200:
            break

    files_info.sort(key=lambda x: x[0], reverse=True)
    recent = [
        {
            "file": rel,
            "modified": datetime.fromtimestamp(mt).strftime("%Y-%m-%d %H:%M"),
            "size_kb": round(sz / 1024, 1),
        }
        for mt, rel, sz in files_info[:12]
    ]

    notes = []
    for path in report_candidates[:3]:
        rd = read_project_file(path, max_chars=1200)
        if "content" in rd:
            notes.append({"file": os.path.relpath(path, canonical), "excerpt": rd["content"][:900]})

    return {
        "project_path": canonical,
        "total_files_scanned": len(files_info),
        "recent_files": recent,
        "report_notes": notes,
    }


def _resolve_ide_exe(ide: str) -> tuple[str, str] | None:
    import tools

    key = re.sub(r"\s+", " ", (ide or "antigravity").strip().lower())
    entry = _IDE_EXECUTABLES.get(key)
    if not entry:
        return None
    label, candidates = entry
    exe = tools._resolve_app_executable(candidates)
    if exe:
        return label, exe
    return None


def open_folder_in_ide(
    folder_path: str,
    ide: str = "antigravity",
    create_if_missing: bool = True,
    agent_prompt: str | None = None,
    submit_prompt: bool = True,
) -> dict[str, Any]:
    """Create/resolve a project folder, open it in Antigravity/Cursor/VS Code, and optionally send an agent brief."""
    safe, canonical, err = resolve_user_path(folder_path, default_base="Desktop")
    if not safe:
        return {"error": err}

    if agent_prompt and jarvis_features.is_sensitive_text(agent_prompt):
        return {"error": "Refused: agent prompt contains sensitive credentials or API keys."}

    if not os.path.isdir(canonical):
        if not create_if_missing:
            return {"error": f"Folder does not exist: '{canonical}'"}
        try:
            os.makedirs(canonical, exist_ok=True)
        except Exception as exc:
            return {"error": f"Could not create folder '{canonical}': {exc}"}

    brief_path = None
    if agent_prompt:
        brief_res = create_project_file(
            os.path.join(canonical, "ALFRED_BRIEF.md"),
            f"# Project Brief\n\n{agent_prompt.strip()}\n",
            overwrite=True,
        )
        if "path" in brief_res:
            brief_path = brief_res["path"]

    resolved = _resolve_ide_exe(ide)
    if not resolved:
        return {"error": f"Could not find installed IDE '{ide}' on this PC."}
    label, ide_exe = resolved

    try:
        subprocess.Popen([ide_exe, "--new-window", canonical], shell=False)
    except Exception as exc:
        return {"error": f"Failed to launch {label}: {exc}"}

    prompt_status = None
    if agent_prompt:
        folder_name = os.path.basename(canonical.rstrip("\\/"))
        ok, _hwnd, title, _err = _focus_window(folder_name, wait_seconds=3.5)
        if not ok:
            ok, _hwnd, title, _err = _focus_window(label.split()[0], wait_seconds=1.5)
        if ok:
            app_hotkey("ctrl+l", window_query=title, wait_seconds=0.3)
            time.sleep(0.35)
            prompt_status = type_into_app(
                agent_prompt.strip(),
                window_query=title,
                field_hint="Chat",
                press_enter=bool(submit_prompt),
                wait_seconds=0.3,
            )
        else:
            prompt_status = {"warning": "IDE launched, but window wasn't ready in time to type the prompt; saved brief to ALFRED_BRIEF.md."}

    return {
        "status": "opened",
        "ide": label,
        "folder": canonical,
        "brief_file": brief_path,
        "agent_prompt_result": prompt_status,
    }
