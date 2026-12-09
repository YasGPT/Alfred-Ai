"""Floating draggable Living Duck companion HUD + expandable Chat Box & Ctrl+Alt+A hotkey.

Pure standard-library tkinter + ctypes RegisterHotKey (zero external GUI dependencies).
Rests as a compact, animated living duckling mascot on screen, expands smoothly into
a floating input + scrollable answer panel so you can chat, analyze websites, and copy
full prompts without staring at a terminal, and exits Alfred cleanly on clicking X.
Degrades cleanly to NullHud in headless or pytest runs.
"""

from __future__ import annotations

import base64
import ctypes
import io
import os
import queue
import re
import threading
import webbrowser
from typing import Any, Callable


_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
_TEXT_EXTS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".scss",
    ".json", ".md", ".txt", ".csv", ".log", ".yaml", ".yml", ".sql",
    ".xml", ".sh", ".bat", ".ps1", ".toml", ".ini", ".cfg",
}
_BLOCKED_ATTACH_NAMES = {".env", ".pem", ".key", "id_rsa", "id_ed25519", ".pfx", ".p12"}
_URL_RE = re.compile(r"https?://[^\s<>\"'`\)\]]+")
_FENCE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)[ \t]*\r?\n?(.*?)```", re.DOTALL)


def load_attachment_from_path(file_path: str) -> tuple[dict[str, Any] | None, str]:
    """Load and safely normalize a user-selected image, PDF, or code/text attachment."""
    raw_path = (file_path or "").strip()
    if not raw_path or not os.path.isfile(raw_path):
        return None, "Selected file could not be found."

    name = os.path.basename(raw_path)
    low_name = name.lower()
    ext = os.path.splitext(low_name)[1]
    if low_name.startswith(".env") or ext in _BLOCKED_ATTACH_NAMES or any(k in low_name for k in ("id_rsa", "id_ed25519", "secret")):
        return None, f"Blocked sensitive file '{name}' for safety."

    try:
        file_size = os.path.getsize(raw_path)
    except OSError as exc:
        return None, f"Cannot read file: {exc}"

    if ext in _IMAGE_EXTS:
        if file_size > 20 * 1024 * 1024:
            return None, f"Image '{name}' exceeds 20MB limit."
        mime = "image/jpeg"
        raw_bytes = b""
        try:
            from PIL import Image

            with Image.open(raw_path) as img:
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGB")
                img.thumbnail((1280, 1280))
                buf = io.BytesIO()
                if ext == ".png":
                    img.save(buf, format="PNG", optimize=True)
                    raw_bytes = buf.getvalue()
                    if len(raw_bytes) <= 2_500_000:
                        mime = "image/png"
                    else:
                        buf = io.BytesIO()
                        img.convert("RGB").save(buf, format="JPEG", quality=82, optimize=True)
                        raw_bytes = buf.getvalue()
                        mime = "image/jpeg"
                else:
                    img.convert("RGB").save(buf, format="JPEG", quality=84, optimize=True)
                    raw_bytes = buf.getvalue()
                    mime = "image/jpeg"
        except Exception:
            if file_size > 4_000_000:
                return None, f"Could not compress large image '{name}' under 4MB."
            with open(raw_path, "rb") as fh:
                raw_bytes = fh.read()
            mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")

        b64 = base64.b64encode(raw_bytes).decode("ascii")
        return {
            "name": name,
            "mime_type": mime,
            "data_base64": b64,
            "kind": "image",
        }, ""

    if ext == ".pdf":
        if file_size > 4_500_000:
            return None, f"PDF '{name}' exceeds 4.5MB limit."
        with open(raw_path, "rb") as fh:
            b64 = base64.b64encode(fh.read()).decode("ascii")
        return {
            "name": name,
            "mime_type": "application/pdf",
            "data_base64": b64,
            "kind": "pdf",
        }, ""

    if ext in _TEXT_EXTS or file_size <= 120_000:
        try:
            with open(raw_path, "r", encoding="utf-8", errors="replace") as fh:
                content = fh.read(45_001)
            if len(content) > 45_000:
                content = content[:45_000] + "\n... [truncated at 45,000 characters]"
            return {
                "name": name,
                "mime_type": "text/plain",
                "text_content": content,
                "kind": "text",
            }, ""
        except Exception as exc:
            return None, f"Could not read text file '{name}': {exc}"

    return None, f"Unsupported attachment type '{ext or name}'."


class NullHud:
    """No-op HUD used in tests or when display/GUI is disabled."""

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def set_status(self, state: str, text: str = "", pending_confirm: bool = False) -> None:
        pass

    def append_chat(self, role: str, text: str) -> None:
        pass

    def begin_stream(self) -> None:
        pass

    def stream_token(self, delta: str) -> None:
        pass

    def end_stream(self, final_text: str = "") -> None:
        pass

    def expand_chat(self) -> None:
        pass

    def set_voice_muted(self, muted: bool) -> None:
        pass

    def is_voice_muted(self) -> bool:
        return False

    def set_sessions(self, sessions: list[dict[str, Any]], active_id: str = "") -> None:
        pass

    def load_transcript(self, messages: list[dict[str, Any]], session_title: str = "") -> None:
        pass

    def add_attachment(self, attachment: dict[str, Any]) -> None:
        pass

    def poll_hotkey(self) -> bool:
        return False

    def poll_confirm(self) -> str | None:
        return None

    def poll_dismiss(self) -> bool:
        return False

    def poll_input(self) -> str | None:
        return None

    def poll_input_payload(self) -> dict[str, Any] | None:
        return None

    def poll_ui_command(self) -> str | None:
        return None

    def poll_stop_generation(self) -> bool:
        return False

    def is_dismissed(self) -> bool:
        return False


class JarvisHud:
    """Floating compact Living Duck companion + expandable Chat/Answer widget."""

    def __init__(
        self,
        on_stop_speaking: Callable[[], None] | None = None,
        on_dismiss: Callable[[], None] | None = None,
        initial_muted: bool = False,
        start_expanded: bool = False,
    ):
        self._on_stop_speaking = on_stop_speaking
        self._on_dismiss = on_dismiss
        self._ui_queue: queue.Queue[tuple] = queue.Queue()
        self._hotkey_events: queue.Queue[bool] = queue.Queue()
        self._confirm_events: queue.Queue[str] = queue.Queue()
        self._dismiss_events: queue.Queue[bool] = queue.Queue()
        self._input_events: queue.Queue[str] = queue.Queue()
        self._input_payload_events: queue.Queue[dict[str, Any]] = queue.Queue()
        self._ui_cmd_events: queue.Queue[str] = queue.Queue()
        self._stop_flag = threading.Event()
        self._dismissed = threading.Event()
        self._voice_muted = threading.Event()
        self._stop_gen_event = threading.Event()
        if initial_muted:
            self._voice_muted.set()
        self._start_expanded = bool(start_expanded)
        self._gui_thread: threading.Thread | None = None
        self._hk_thread: threading.Thread | None = None
        self._ready = threading.Event()

    def start(self) -> None:
        if self._gui_thread is not None:
            return
        self._dismissed.clear()
        self._stop_flag.clear()
        self._gui_thread = threading.Thread(target=self._run_tk, daemon=True)
        self._gui_thread.start()
        self._hk_thread = threading.Thread(target=self._run_hotkey_listener, daemon=True)
        self._hk_thread.start()
        self._ready.wait(timeout=1.5)

    def stop(self) -> None:
        self._stop_flag.set()
        self._ui_queue.put(("quit",))
        t = self._gui_thread
        if t is not None and t.is_alive() and threading.current_thread() is not t:
            t.join(timeout=1.2)
        self._gui_thread = None

    def dismiss(self) -> None:
        """Dismiss the companion widget and signal Alfred to go offline and exit."""
        if not self._dismissed.is_set():
            self._dismissed.set()
            self._dismiss_events.put(True)
        if self._on_stop_speaking:
            try:
                self._on_stop_speaking()
            except Exception:
                pass
        if self._on_dismiss:
            try:
                self._on_dismiss()
            except Exception:
                pass
        self.stop()

    def set_status(self, state: str, text: str = "", pending_confirm: bool = False) -> None:
        if not self._dismissed.is_set():
            self._ui_queue.put(("state", state, text, pending_confirm))

    def append_chat(self, role: str, text: str) -> None:
        if not self._dismissed.is_set() and text:
            self._ui_queue.put(("append_chat", role, text))

    def begin_stream(self) -> None:
        self._stop_gen_event.clear()
        if not self._dismissed.is_set():
            self._ui_queue.put(("begin_stream",))

    def stream_token(self, delta: str) -> None:
        if not self._dismissed.is_set() and delta:
            self._ui_queue.put(("stream_token", delta))

    def end_stream(self, final_text: str = "") -> None:
        if not self._dismissed.is_set():
            self._ui_queue.put(("end_stream", final_text))

    def expand_chat(self) -> None:
        if not self._dismissed.is_set():
            self._ui_queue.put(("expand",))

    def set_voice_muted(self, muted: bool) -> None:
        if muted:
            self._voice_muted.set()
        else:
            self._voice_muted.clear()
        if not self._dismissed.is_set():
            self._ui_queue.put(("sync_mute", muted))

    def is_voice_muted(self) -> bool:
        return self._voice_muted.is_set()

    def set_sessions(self, sessions: list[dict[str, Any]], active_id: str = "") -> None:
        if not self._dismissed.is_set():
            self._ui_queue.put(("set_sessions", list(sessions or []), str(active_id or "")))

    def load_transcript(self, messages: list[dict[str, Any]], session_title: str = "") -> None:
        if not self._dismissed.is_set():
            self._ui_queue.put(("load_transcript", list(messages or []), str(session_title or "")))

    def add_attachment(self, attachment: dict[str, Any]) -> None:
        if not self._dismissed.is_set() and isinstance(attachment, dict):
            self._ui_queue.put(("add_attachment", dict(attachment)))

    def poll_hotkey(self) -> bool:
        try:
            self._hotkey_events.get_nowait()
            return True
        except queue.Empty:
            return False

    def poll_confirm(self) -> str | None:
        try:
            return self._confirm_events.get_nowait()
        except queue.Empty:
            return None

    def poll_dismiss(self) -> bool:
        try:
            self._dismiss_events.get_nowait()
            return True
        except queue.Empty:
            return False

    def poll_input(self) -> str | None:
        try:
            return self._input_events.get_nowait()
        except queue.Empty:
            try:
                payload = self._input_payload_events.get_nowait()
                return str(payload.get("text") or "") or None
            except queue.Empty:
                return None

    def poll_input_payload(self) -> dict[str, Any] | None:
        try:
            return self._input_payload_events.get_nowait()
        except queue.Empty:
            try:
                txt = self._input_events.get_nowait()
                return {"text": txt, "attachments": []}
            except queue.Empty:
                return None

    def poll_ui_command(self) -> str | None:
        try:
            return self._ui_cmd_events.get_nowait()
        except queue.Empty:
            return None

    def poll_stop_generation(self) -> bool:
        if self._stop_gen_event.is_set():
            self._stop_gen_event.clear()
            return True
        return False

    def is_dismissed(self) -> bool:
        return self._dismissed.is_set()

    def _run_hotkey_listener(self) -> None:
        """Listen for Ctrl+Alt+A globally on Windows via user32.RegisterHotKey."""
        MOD_ALT = 0x0001
        MOD_CONTROL = 0x0002
        VK_A = 0x41
        WM_HOTKEY = 0x0312
        PM_REMOVE = 0x0001
        HOTKEY_ID = 101

        try:
            user32 = ctypes.windll.user32
            if not user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_ALT, VK_A):
                return
        except Exception:
            return

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        class MSG(ctypes.Structure):
            _fields_ = [
                ("hwnd", ctypes.c_void_p),
                ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_uint),
                ("pt", POINT),
            ]

        msg = MSG()
        try:
            while not self._stop_flag.is_set():
                if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                    if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                        if self._on_stop_speaking:
                            self._on_stop_speaking()
                        self._hotkey_events.put(True)
                else:
                    self._stop_flag.wait(0.08)
        finally:
            try:
                user32.UnregisterHotKey(None, HOTKEY_ID)
            except Exception:
                pass

    def _run_tk(self) -> None:
        import gc
        try:
            import tkinter as tk
        except Exception:
            self._ready.set()
            return
        try:
            self._run_tk_session()
        finally:
            try:
                tk._default_root = None  # type: ignore[attr-defined]
            except Exception:
                pass
            gc.collect()

    def _run_tk_session(self) -> None:
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
        except Exception:
            self._ready.set()
            return

        root.overrideredirect(True)
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", 0.96)
        except Exception:
            pass

        COMPACT_W, COMPACT_H = 88, 66
        EXPAND_W, EXPAND_H = 440, 520
        PLACEHOLDER = "Ask Alfred anything or paste website URL..."

        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()

        ui_state: dict[str, Any] = {
            "expanded": self._start_expanded,
            "state": "online",
            "tick": 0,
            "streaming": False,
            "stream_chars": [],
            "has_placeholder": True,
            "cur_w": EXPAND_W if self._start_expanded else COMPACT_W,
            "cur_h": EXPAND_H if self._start_expanded else COMPACT_H,
            "attachments": [],
            "sessions": [],
            "active_session_id": "",
            "history_open": False,
            "chat_widgets": [],
            "link_tags": [],
            "link_counter": 0,
        }

        init_w = ui_state["cur_w"]
        init_h = ui_state["cur_h"]
        init_x = max(10, sw - init_w - 20)
        init_y = max(10, sh - init_h - 62)
        root.geometry(f"{init_w}x{init_h}+{init_x}+{init_y}")
        root.configure(bg="#1E293B")

        outer = tk.Frame(root, bg="#0B111E")
        outer.pack(fill="both", expand=True, padx=1, pady=1)

        # ==================== COMPACT LIVING DUCK VIEW ====================
        compact_frame = tk.Frame(outer, bg="#0B111E", padx=4, pady=3)

        compact_top = tk.Frame(compact_frame, bg="#0B111E")
        compact_top.pack(fill="x")

        mini_dot = tk.Label(
            compact_top, text="●", fg="#22C55E", bg="#0B111E", font=("Segoe UI", 8),
        )
        mini_dot.pack(side="left", padx=(3, 0))

        mini_tag = tk.Label(
            compact_top, text="Chat", fg="#94A3B8", bg="#0B111E",
            font=("Segoe UI", 7, "bold"), cursor="hand2",
        )
        mini_tag.pack(side="left", padx=(3, 0))

        compact_close = tk.Button(
            compact_top,
            text="✕",
            fg="#94A3B8",
            bg="#0B111E",
            activeforeground="#FFFFFF",
            activebackground="#DC2626",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=4,
            pady=0,
            cursor="hand2",
            command=lambda: _handle_close(),
        )
        compact_close.pack(side="right")
        compact_close.bind("<Enter>", lambda _e: compact_close.configure(fg="#FFFFFF", bg="#DC2626"))
        compact_close.bind("<Leave>", lambda _e: compact_close.configure(fg="#94A3B8", bg="#0B111E"))

        compact_duck = tk.Canvas(
            compact_frame, width=72, height=40, bg="#0B111E",
            highlightthickness=0, bd=0, cursor="hand2",
        )
        compact_duck.pack()

        # ==================== EXPANDED FLOATING CHAT BOX ====================
        exp_frame = tk.Frame(outer, bg="#0B111E", padx=10, pady=8)

        exp_header = tk.Frame(exp_frame, bg="#0B111E")
        exp_header.pack(fill="x", pady=(0, 6))

        header_duck = tk.Canvas(
            exp_header, width=36, height=30, bg="#0B111E",
            highlightthickness=0, bd=0, cursor="fleur",
        )
        header_duck.pack(side="left", padx=(0, 6))

        title_col = tk.Frame(exp_header, bg="#0B111E")
        title_col.pack(side="left")

        title_row = tk.Frame(title_col, bg="#0B111E")
        title_row.pack(anchor="w")

        brand_lbl = tk.Label(
            title_row, text="ALFRED", fg="#F8FAFC", bg="#0B111E",
            font=("Georgia", 10, "bold"), cursor="fleur",
        )
        brand_lbl.pack(side="left")

        badge_lbl = tk.Label(
            title_row, text="ONLINE", fg="#38BDF8", bg="#13233A",
            font=("Segoe UI", 7, "bold"), padx=5, pady=1,
        )
        badge_lbl.pack(side="left", padx=(6, 0))

        status_sub = tk.Label(
            title_col, text="Living Duck · Ctrl+Alt+A", fg="#22C55E",
            bg="#0B111E", font=("Segoe UI", 8), cursor="fleur",
        )
        status_sub.pack(anchor="w")

        def make_hdr_btn(parent, label: str, cmd: Callable[[], None], bg="#162033", fg="#E2E8F0"):
            return tk.Button(
                parent, text=label, fg=fg, bg=bg, activeforeground="#FFFFFF",
                activebackground="#334155", relief="flat", bd=0,
                font=("Segoe UI", 8, "bold"), padx=6, pady=3, cursor="hand2", command=cmd,
            )

        exp_close = make_hdr_btn(exp_header, "✕", lambda: _handle_close(), bg="#0B111E", fg="#94A3B8")
        exp_close.pack(side="right", padx=(2, 0))
        exp_close.bind("<Enter>", lambda _e: exp_close.configure(fg="#FFFFFF", bg="#DC2626"))
        exp_close.bind("<Leave>", lambda _e: exp_close.configure(fg="#94A3B8", bg="#0B111E"))

        min_btn = make_hdr_btn(exp_header, "▾", lambda: set_expanded(False), bg="#162033", fg="#CBD5E1")
        min_btn.pack(side="right", padx=(2, 0))

        def toggle_mute_ui() -> None:
            now_muted = not self._voice_muted.is_set()
            self.set_voice_muted(now_muted)
            if now_muted and self._on_stop_speaking:
                try:
                    self._on_stop_speaking()
                except Exception:
                    pass
            self._ui_cmd_events.put("mute" if now_muted else "voice")

        mute_btn = make_hdr_btn(
            exp_header,
            "🔇" if self._voice_muted.is_set() else "🔊",
            toggle_mute_ui,
            bg="#162033",
            fg="#CBD5E1",
        )
        mute_btn.pack(side="right", padx=(2, 0))

        copy_btn = make_hdr_btn(exp_header, "Copy", lambda: self._ui_cmd_events.put("copy"))
        copy_btn.pack(side="right", padx=(2, 0))

        new_btn = make_hdr_btn(
            exp_header,
            "New",
            lambda: (_clear_transcript("Started fresh chat."), self._ui_cmd_events.put("new")),
        )
        new_btn.pack(side="right", padx=(2, 0))

        # Collapsible Synced Session Switcher Panel (Desktop <-> Mobile SQLite sessions)
        sessions_panel = tk.Frame(exp_frame, bg="#131C2E", padx=6, pady=5)

        def _render_sessions_panel() -> None:
            for child in sessions_panel.winfo_children():
                child.destroy()
            hdr = tk.Frame(sessions_panel, bg="#131C2E")
            hdr.pack(fill="x", pady=(0, 4))
            tk.Label(
                hdr, text="Synced Chats (Desktop & Mobile)", fg="#94A3B8",
                bg="#131C2E", font=("Segoe UI", 8, "bold"),
            ).pack(side="left")
            tk.Button(
                hdr, text="↻ Refresh", fg="#38BDF8", bg="#1E293B", relief="flat", bd=0,
                font=("Segoe UI", 7, "bold"), padx=6, pady=1, cursor="hand2",
                command=lambda: self._ui_cmd_events.put("refresh_sessions"),
            ).pack(side="right")

            items = ui_state["sessions"][:8]
            if not items:
                tk.Label(
                    sessions_panel, text="No saved sessions yet — start chatting below.",
                    fg="#64748B", bg="#131C2E", font=("Segoe UI", 8, "italic"),
                ).pack(anchor="w", pady=2)
                return

            active_id = ui_state["active_session_id"]
            for s in items:
                sid = str(s.get("session_id") or s.get("id") or "")
                title = str(s.get("title") or "New Chat").strip() or "New Chat"
                if len(title) > 34:
                    title = title[:31] + "..."
                cnt = s.get("message_count", 0)
                is_cur = sid and sid == active_id
                prefix = "● " if is_cur else "   "
                btn = tk.Button(
                    sessions_panel,
                    text=f"{prefix}{title} ({cnt})",
                    anchor="w",
                    fg="#FACC15" if is_cur else "#E2E8F0",
                    bg="#1E293B" if is_cur else "#131C2E",
                    activeforeground="#FFFFFF",
                    activebackground="#27344D",
                    relief="flat",
                    bd=0,
                    font=("Segoe UI", 8, "bold" if is_cur else "normal"),
                    padx=6,
                    pady=3,
                    cursor="hand2",
                    command=lambda s_id=sid: _select_session(s_id),
                )
                btn.pack(fill="x", pady=1)

        def _toggle_history_panel(force: bool | None = None) -> None:
            show = (not ui_state["history_open"]) if force is None else bool(force)
            ui_state["history_open"] = show
            if show:
                _render_sessions_panel()
                sessions_panel.pack(fill="x", pady=(0, 6), before=chat_wrap)
                chats_btn.configure(bg="#1D4ED8", fg="#FFFFFF")
                self._ui_cmd_events.put("refresh_sessions")
            else:
                sessions_panel.pack_forget()
                chats_btn.configure(bg="#162033", fg="#E2E8F0")

        def _select_session(session_id: str) -> None:
            _toggle_history_panel(False)
            if session_id:
                ui_state["active_session_id"] = session_id
                self._ui_cmd_events.put(f"load_session:{session_id}")

        chats_btn = make_hdr_btn(exp_header, "Chats", lambda: _toggle_history_panel())
        chats_btn.pack(side="right", padx=(2, 0))

        # Scrollable Chat & Answer Transcript Box
        chat_wrap = tk.Frame(exp_frame, bg="#111827", bd=1, relief="flat")
        chat_wrap.pack(fill="both", expand=True)

        chat_scroll = tk.Scrollbar(chat_wrap, bg="#1E293B", troughcolor="#0F172A")
        chat_scroll.pack(side="right", fill="y")

        chat_box = tk.Text(
            chat_wrap,
            wrap="word",
            bg="#0F172A",
            fg="#E2E8F0",
            insertbackground="#38BDF8",
            selectbackground="#1D4ED8",
            font=("Segoe UI", 10),
            padx=10,
            pady=8,
            relief="flat",
            bd=0,
            yscrollcommand=chat_scroll.set,
        )
        chat_box.pack(side="left", fill="both", expand=True)
        chat_scroll.config(command=chat_box.yview)

        chat_box.tag_configure("user_lbl", foreground="#38BDF8", font=("Segoe UI", 8, "bold"))
        chat_box.tag_configure("user_txt", foreground="#F8FAFC", font=("Segoe UI", 10))
        chat_box.tag_configure("bot_lbl", foreground="#FACC15", font=("Segoe UI", 8, "bold"))
        chat_box.tag_configure("bot_txt", foreground="#E2E8F0", font=("Segoe UI", 10))
        chat_box.tag_configure("bot_bold", foreground="#F8FAFC", font=("Segoe UI", 10, "bold"))
        chat_box.tag_configure("bot_h", foreground="#FDE047", font=("Segoe UI", 11, "bold"))
        chat_box.tag_configure("inline_code", foreground="#FDE68A", background="#1E293B", font=("Consolas", 9))
        chat_box.tag_configure("code_blk", foreground="#A5F3FC", background="#090E1A", font=("Consolas", 9), lmargin1=8, lmargin2=8, rmargin=8)
        chat_box.tag_configure("link", foreground="#38BDF8", underline=True, font=("Segoe UI", 10))
        chat_box.tag_configure("sys_txt", foreground="#94A3B8", font=("Segoe UI", 8, "italic"))

        chat_box.insert(
            "end",
            "Alfred Duck is ready.\nType any question, paste a https:// URL, or attach an image/PDF/code file below.\n",
            "sys_txt",
        )
        chat_box.configure(state="disabled")

        def _open_url_safe(url: str) -> None:
            if url.startswith(("http://", "https://")):
                try:
                    webbrowser.open(url)
                except Exception:
                    pass

        def _copy_to_tk_clipboard(text_val: str, btn_ref: tk.Button | None = None) -> None:
            try:
                root.clipboard_clear()
                root.clipboard_append(text_val)
                if btn_ref is not None and btn_ref.winfo_exists():
                    btn_ref.configure(text="Copied ✓", fg="#22C55E")
                    root.after(1400, lambda b=btn_ref: b.winfo_exists() and b.configure(text="Copy", fg="#E2E8F0"))
            except Exception:
                pass

        def _insert_inline_segment(line_txt: str, base_tag: str = "bot_txt") -> None:
            token_re = re.compile(r"(https?://[^\s<>\"'`\)\]]+|`[^`\n]+`|\*\*[^*\n]+\*\*)")
            pos = 0
            for m in token_re.finditer(line_txt):
                if m.start() > pos:
                    chat_box.insert("end", line_txt[pos:m.start()], base_tag)
                tok = m.group(0)
                if tok.startswith(("http://", "https://")):
                    ui_state["link_counter"] += 1
                    ltag = f"url_{ui_state['link_counter']}"
                    ui_state["link_tags"].append(ltag)
                    chat_box.tag_configure(ltag, foreground="#38BDF8", underline=True, font=("Segoe UI", 10))
                    chat_box.tag_bind(ltag, "<Button-1>", lambda _e, u=tok: _open_url_safe(u))
                    chat_box.tag_bind(ltag, "<Enter>", lambda _e: chat_box.configure(cursor="hand2"))
                    chat_box.tag_bind(ltag, "<Leave>", lambda _e: chat_box.configure(cursor="xterm"))
                    chat_box.insert("end", tok, ("link", ltag))
                elif tok.startswith("`") and tok.endswith("`") and len(tok) >= 2:
                    chat_box.insert("end", tok[1:-1], "inline_code")
                elif tok.startswith("**") and tok.endswith("**") and len(tok) >= 4:
                    chat_box.insert("end", tok[2:-2], "bot_bold")
                else:
                    chat_box.insert("end", tok, base_tag)
                pos = m.end()
            if pos < len(line_txt):
                chat_box.insert("end", line_txt[pos:], base_tag)

        def _insert_plain_markdown(chunk: str) -> None:
            for line in chunk.splitlines(keepends=True):
                stripped = line.lstrip()
                if stripped.startswith(("# ", "## ", "### ")):
                    clean_h = stripped.lstrip("#").strip()
                    suffix = "\n" if line.endswith("\n") else ""
                    chat_box.insert("end", clean_h + suffix, "bot_h")
                else:
                    _insert_inline_segment(line, "bot_txt")

        def _render_markdown_into_chat(text: str) -> None:
            clean = (text or "").strip()
            if not clean:
                return
            pos = 0
            for m in _FENCE_RE.finditer(clean):
                if m.start() > pos:
                    _insert_plain_markdown(clean[pos:m.start()])
                lang = (m.group(1) or "code").strip().lower() or "code"
                code_body = (m.group(2) or "").strip("\r\n")
                if not chat_box.get("end-2c", "end-1c") == "\n":
                    chat_box.insert("end", "\n", "bot_txt")
                bar = tk.Frame(chat_box, bg="#1E293B", padx=6, pady=2)
                lbl = tk.Label(bar, text=f"  {lang.upper()}  ", fg="#94A3B8", bg="#1E293B", font=("Consolas", 8, "bold"))
                lbl.pack(side="left")
                cbtn = tk.Button(
                    bar, text="Copy", fg="#E2E8F0", bg="#0F172A", activeforeground="#FFFFFF",
                    activebackground="#334155", relief="flat", bd=0,
                    font=("Segoe UI", 8, "bold"), padx=7, pady=1, cursor="hand2",
                )
                cbtn.configure(command=lambda cb=code_body, b=cbtn: _copy_to_tk_clipboard(cb, b))
                cbtn.pack(side="right", padx=(10, 0))
                ui_state["chat_widgets"].append(bar)
                chat_box.window_create("end", window=bar)
                chat_box.insert("end", "\n", "bot_txt")
                chat_box.insert("end", f"{code_body}\n", "code_blk")
                pos = m.end()
            if pos < len(clean):
                _insert_plain_markdown(clean[pos:])
            if not clean.endswith("\n"):
                chat_box.insert("end", "\n", "bot_txt")

        def _clear_transcript(notice: str = "Started fresh chat.") -> None:
            chat_box.configure(state="normal")
            for w in ui_state["chat_widgets"]:
                try:
                    w.destroy()
                except Exception:
                    pass
            ui_state["chat_widgets"].clear()
            for ltag in ui_state["link_tags"]:
                try:
                    chat_box.tag_delete(ltag)
                except Exception:
                    pass
            ui_state["link_tags"].clear()
            chat_box.delete("1.0", "end")
            if notice:
                chat_box.insert("end", f"{notice}\n", "sys_txt")
            chat_box.configure(state="disabled")

        def _append_chat_line(role: str, content: str) -> None:
            clean = (content or "").strip()
            if not clean:
                return
            chat_box.configure(state="normal")
            if chat_box.index("end-1c") != "1.0":
                chat_box.insert("end", "\n")
            if role == "user":
                chat_box.insert("end", "YOU\n", "user_lbl")
                chat_box.insert("end", f"{clean}\n", "user_txt")
            elif role == "system":
                chat_box.insert("end", f"{clean}\n", "sys_txt")
            else:
                chat_box.insert("end", "ALFRED\n", "bot_lbl")
                _render_markdown_into_chat(clean)
            chat_box.see("end")
            chat_box.configure(state="disabled")

        # Contextual Action / Confirm Row
        action_bar = tk.Frame(exp_frame, bg="#0B111E")
        action_bar.pack(fill="x", pady=(6, 4))

        def make_act_btn(label: str, fg: str, bg: str, cmd: Callable[[], None]):
            return tk.Button(
                action_bar, text=label, fg=fg, bg=bg, activeforeground=fg,
                activebackground="#334155", relief="flat", bd=0,
                font=("Segoe UI", 8, "bold"), padx=7, pady=3, cursor="hand2", command=cmd,
            )

        def _trigger_stop_gen() -> None:
            self._stop_gen_event.set()
            if self._on_stop_speaking:
                try:
                    self._on_stop_speaking()
                except Exception:
                    pass
            self._ui_cmd_events.put("stop_gen")

        stop_gen_btn = make_act_btn("⏹ Stop", "#FFFFFF", "#DC2626", _trigger_stop_gen)
        stop_btn = make_act_btn("Stop Voice", "#0F172A", "#F8FAFC", lambda: self._on_stop_speaking and self._on_stop_speaking())
        yes_btn = make_act_btn("Yes", "#0F172A", "#38BDF8", lambda: self._confirm_events.put("yes"))
        no_btn = make_act_btn("No", "#F8FAFC", "#1E293B", lambda: self._confirm_events.put("no"))
        site_btn = make_act_btn("🌐 Site", "#FDE047", "#172554", lambda: _prefill_site())
        attach_btn = make_act_btn("+ File", "#E2E8F0", "#1E293B", lambda: _pick_attachment_file())
        screen_btn = make_act_btn("📷 Screen", "#93C5FD", "#172554", lambda: self._ui_cmd_events.put("capture_screen"))
        talk_btn = make_act_btn("🎙 Talk", "#E2E8F0", "#1E293B", lambda: self._hotkey_events.put(True))

        site_btn.pack(side="left", padx=(0, 4))
        attach_btn.pack(side="left", padx=(0, 4))
        screen_btn.pack(side="left", padx=(0, 4))
        talk_btn.pack(side="right")

        # Removable Attachment Pills Strip
        attach_bar = tk.Frame(exp_frame, bg="#0B111E")

        def _render_attachments() -> None:
            for child in attach_bar.winfo_children():
                child.destroy()
            atts = ui_state["attachments"]
            if not atts:
                attach_bar.pack_forget()
                return
            if not attach_bar.winfo_ismapped():
                attach_bar.pack(fill="x", pady=(0, 4), before=input_row)
            for idx, att in enumerate(atts):
                raw_name = str(att.get("name") or "file")
                short_name = raw_name if len(raw_name) <= 18 else raw_name[:15] + "..."
                icon = "🖼" if str(att.get("mime_type", "")).startswith("image/") else ("📄" if str(att.get("mime_type")) == "application/pdf" else "📝")
                pill = tk.Frame(attach_bar, bg="#1E293B", padx=5, pady=2)
                pill.pack(side="left", padx=(0, 4))
                tk.Label(
                    pill, text=f"{icon} {short_name}", fg="#E2E8F0", bg="#1E293B",
                    font=("Segoe UI", 8),
                ).pack(side="left")
                tk.Button(
                    pill, text="✕", fg="#94A3B8", bg="#1E293B", activeforeground="#FFFFFF",
                    activebackground="#DC2626", relief="flat", bd=0,
                    font=("Segoe UI", 7, "bold"), padx=3, cursor="hand2",
                    command=lambda i=idx: _remove_attachment(i),
                ).pack(side="left", padx=(3, 0))

        def _remove_attachment(idx: int) -> None:
            if 0 <= idx < len(ui_state["attachments"]):
                ui_state["attachments"].pop(idx)
                _render_attachments()

        def _pick_attachment_file() -> None:
            if len(ui_state["attachments"]) >= 4:
                _append_chat_line("system", "Maximum 4 files can be attached per message.")
                return
            try:
                chosen = filedialog.askopenfilename(
                    parent=root,
                    title="Attach Image, PDF, or Code File",
                    filetypes=[
                        ("Supported files", "*.png *.jpg *.jpeg *.webp *.bmp *.gif *.pdf *.py *.js *.ts *.tsx *.jsx *.html *.css *.json *.md *.txt *.csv *.log"),
                        ("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"),
                        ("PDF Documents", "*.pdf"),
                        ("All files", "*.*"),
                    ],
                )
            except Exception:
                return
            if not chosen:
                return

            def _bg_load() -> None:
                att, err = load_attachment_from_path(chosen)
                if err:
                    self._ui_queue.put(("append_chat", "system", err))
                elif att:
                    self._ui_queue.put(("add_attachment", att))

            threading.Thread(target=_bg_load, daemon=True).start()

        # User Input Box + Send Button
        input_row = tk.Frame(exp_frame, bg="#111827", padx=6, pady=6)
        input_row.pack(fill="x")

        user_entry = tk.Text(
            input_row,
            height=2,
            wrap="word",
            bg="#111827",
            fg="#64748B",
            insertbackground="#F8FAFC",
            font=("Segoe UI", 10),
            relief="flat",
            bd=0,
        )
        user_entry.insert("1.0", PLACEHOLDER)
        user_entry.pack(side="left", fill="both", expand=True, padx=(2, 6))

        def _clear_placeholder(_event=None) -> None:
            if ui_state["has_placeholder"]:
                ui_state["has_placeholder"] = False
                user_entry.delete("1.0", "end")
                user_entry.configure(fg="#F8FAFC")

        def _restore_placeholder(_event=None) -> None:
            if not user_entry.get("1.0", "end").strip():
                ui_state["has_placeholder"] = True
                user_entry.delete("1.0", "end")
                user_entry.insert("1.0", PLACEHOLDER)
                user_entry.configure(fg="#64748B")

        def _prefill_site() -> None:
            _clear_placeholder()
            user_entry.delete("1.0", "end")
            user_entry.insert("1.0", "/website https://")
            user_entry.focus_set()

        def _submit_input(_event=None) -> str:
            atts = list(ui_state["attachments"])
            if ui_state["has_placeholder"]:
                txt = ""
            else:
                txt = user_entry.get("1.0", "end").strip()
            if not txt and not atts:
                return "break"
            if not txt and atts:
                txt = "Analyze the attached file(s) and explain clearly."
            user_entry.delete("1.0", "end")
            if ui_state["has_placeholder"]:
                ui_state["has_placeholder"] = False
                user_entry.configure(fg="#F8FAFC")
            ui_state["attachments"].clear()
            _render_attachments()
            display_txt = txt if not atts else f"{txt}\n[Attached: {', '.join(a.get('name', 'file') for a in atts)}]"
            _append_chat_line("user", display_txt)
            self._input_payload_events.put({"text": txt, "attachments": atts})
            return "break"

        def _on_key_return(event) -> str | None:
            if event.state & 0x0001:  # Shift pressed -> allow newline
                return None
            return _submit_input()

        user_entry.bind("<FocusIn>", _clear_placeholder)
        user_entry.bind("<FocusOut>", _restore_placeholder)
        user_entry.bind("<Return>", _on_key_return)

        send_btn = tk.Button(
            input_row,
            text="Send",
            fg="#0B111E",
            bg="#FACC15",
            activeforeground="#0B111E",
            activebackground="#FDE047",
            relief="flat",
            bd=0,
            font=("Segoe UI", 9, "bold"),
            padx=11,
            pady=6,
            cursor="hand2",
            command=_submit_input,
        )
        send_btn.pack(side="right", anchor="s")

        # ==================== EXPAND / COLLAPSE LAYOUT ====================
        def set_expanded(expand: bool) -> None:
            ui_state["expanded"] = expand
            anchor_right = root.winfo_x() + ui_state["cur_w"]
            anchor_bottom = root.winfo_y() + ui_state["cur_h"]
            compact_frame.pack_forget()
            exp_frame.pack_forget()
            if expand:
                nw, nh = EXPAND_W, EXPAND_H
                exp_frame.pack(fill="both", expand=True)
                nx = max(8, min(sw - nw - 8, anchor_right - nw))
                ny = max(8, min(sh - nh - 48, anchor_bottom - nh))
                ui_state["cur_w"], ui_state["cur_h"] = nw, nh
                root.geometry(f"{nw}x{nh}+{nx}+{ny}")
                root.after(40, lambda: chat_box.see("end"))
            else:
                nw, nh = COMPACT_W, COMPACT_H
                compact_frame.pack(fill="both", expand=True)
                nx = max(8, min(sw - nw - 8, anchor_right - nw))
                ny = max(8, min(sh - nh - 48, anchor_bottom - nh))
                ui_state["cur_w"], ui_state["cur_h"] = nw, nh
                root.geometry(f"{nw}x{nh}+{nx}+{ny}")

        if self._start_expanded:
            exp_frame.pack(fill="both", expand=True)
        else:
            compact_frame.pack(fill="both", expand=True)

        # ==================== DRAG + CLICK-TO-EXPAND ====================
        drag_state = {"dx": 0, "dy": 0, "sx": 0, "sy": 0, "moved": False}

        def start_drag(event) -> None:
            drag_state["dx"] = event.x_root - root.winfo_x()
            drag_state["dy"] = event.y_root - root.winfo_y()
            drag_state["sx"] = event.x_root
            drag_state["sy"] = event.y_root
            drag_state["moved"] = False

        def on_drag(event) -> None:
            if abs(event.x_root - drag_state["sx"]) > 4 or abs(event.y_root - drag_state["sy"]) > 4:
                drag_state["moved"] = True
            cw, ch = ui_state["cur_w"], ui_state["cur_h"]
            nx = max(0, min(sw - cw, event.x_root - drag_state["dx"]))
            ny = max(0, min(sh - ch, event.y_root - drag_state["dy"]))
            root.geometry(f"+{nx}+{ny}")

        def on_compact_release(_event) -> None:
            if not drag_state["moved"]:
                set_expanded(True)

        for w_compact in (compact_frame, compact_top, compact_duck, mini_dot, mini_tag):
            w_compact.bind("<ButtonPress-1>", start_drag)
            w_compact.bind("<B1-Motion>", on_drag)
            w_compact.bind("<ButtonRelease-1>", on_compact_release)

        for w_hdr in (exp_header, header_duck, title_col, title_row, brand_lbl, badge_lbl, status_sub):
            w_hdr.bind("<ButtonPress-1>", start_drag)
            w_hdr.bind("<B1-Motion>", on_drag)

        # ==================== LIVING DUCK ANIMATION ====================
        _PALETTE = {
            "online": ("#22C55E", "#FACC15", "#13233A", "ONLINE", "Alfred Duck online"),
            "ready": ("#22C55E", "#FACC15", "#13233A", "ONLINE", "Alfred Duck online"),
            "listening": ("#22C55E", "#4ADE80", "#123524", "LISTENING", "Listening to you..."),
            "thinking": ("#F59E0B", "#FBBF24", "#2E2210", "THINKING", "Thinking deeply..."),
            "working": ("#38BDF8", "#60A5FA", "#13253F", "WORKING", "Analyzing / running..."),
            "speaking": ("#38BDF8", "#FDE047", "#1A2942", "SPEAKING", "Speaking..."),
            "idle": ("#64748B", "#94A3B8", "#1E293B", "IDLE", "Standing by"),
        }

        def draw_duck(canvas, w_scale: float = 1.0, y_off: int = 0) -> None:
            canvas.delete("all")
            st = ui_state["state"]
            tick = ui_state["tick"]
            dot_col, accent, _pill, _lbl, _sub = _PALETTE.get(st, _PALETTE["online"])

            bob = -2 if (tick % 14) < 7 else 0
            wing_dy = -2 if (st in ("thinking", "working", "speaking") and (tick % 6) < 3) else 0
            blink = (tick % 32) == 0 and st in ("online", "ready", "idle")
            quack = st == "speaking" and (tick % 5) < 3

            def sx(val: float) -> float:
                return val * w_scale

            def sy(val: float) -> float:
                return val * w_scale + bob + y_off

            # Subtle live ring when listening/thinking/speaking
            if st in ("listening", "thinking", "working", "speaking"):
                pulse = 1 if (tick % 8) < 4 else 0
                canvas.create_oval(
                    sx(10 - pulse), sy(4 - pulse), sx(62 + pulse), sy(36 + pulse),
                    outline=dot_col, width=1,
                )

            # Little duck water ripple under body
            canvas.create_arc(
                sx(15), sy(30), sx(56), sy(38),
                start=190, extent=160, style="arc", outline=accent if st == "listening" else "#334155", width=1,
            )

            # Fluffy head tuft feather
            canvas.create_line(sx(31), sy(4), sx(29), sy(8), fill="#FDE047", width=2)
            canvas.create_line(sx(34), sy(3), sx(33), sy(8), fill="#FACC15", width=2)

            # Chubby yellow duck body + tail flip
            canvas.create_oval(sx(18), sy(18), sx(48), sy(34), fill="#EAB308", outline="#CA8A04", width=1)
            canvas.create_polygon(
                sx(15), sy(21), sx(22), sy(22), sx(20), sy(28),
                fill="#FACC15", outline="",
            )

            # Wing flap animation
            canvas.create_oval(
                sx(23), sy(22 + wing_dy), sx(39), sy(31 + wing_dy),
                fill="#FEF08A", outline="#EAB308", width=1,
            )

            # Cute round duck head
            canvas.create_oval(sx(24), sy(7), sx(48), sy(26), fill="#FACC15", outline="#CA8A04", width=1)

            # Rosy blush cheek
            canvas.create_oval(sx(36), sy(17), sx(42), sy(21), fill="#FDA4AF", outline="")

            # Expressive living eye
            if blink:
                canvas.create_line(sx(35), sy(14), sx(40), sy(14), fill="#0F172A", width=2)
            else:
                canvas.create_oval(sx(35), sy(11), sx(41), sy(17), fill="#0F172A", outline="")
                canvas.create_oval(sx(37), sy(12), sx(39), sy(14), fill="#FFFFFF", outline="")

            # Orange duck bill (quacks open gently while speaking)
            if quack:
                canvas.create_oval(sx(45), sy(14), sx(57), sy(20), fill="#FB923C", outline="#EA580C", width=1)
                canvas.create_oval(sx(46), sy(19), sx(56), sy(23), fill="#EA580C", outline="")
            else:
                canvas.create_oval(sx(45), sy(15), sx(57), sy(21), fill="#FB923C", outline="#EA580C", width=1)

        after_ref = {"id": None}

        def _shutdown_tk() -> None:
            if after_ref["id"] is not None:
                try:
                    root.after_cancel(after_ref["id"])
                except Exception:
                    pass
                after_ref["id"] = None
            for b in (
                compact_close, exp_close, min_btn, mute_btn, copy_btn, new_btn, chats_btn,
                stop_gen_btn, stop_btn, yes_btn, no_btn, site_btn, attach_btn, screen_btn, talk_btn, send_btn,
            ):
                try:
                    b.configure(command="")
                except Exception:
                    pass
            try:
                root.withdraw()
            except Exception:
                pass
            try:
                root.quit()
            except Exception:
                pass
            try:
                root.destroy()
            except Exception:
                pass

        def _handle_close() -> None:
            _shutdown_tk()
            self.dismiss()

        root.protocol("WM_DELETE_WINDOW", _handle_close)

        def pump() -> None:
            if self._stop_flag.is_set() or self._dismissed.is_set():
                _shutdown_tk()
                return
            try:
                while True:
                    evt = self._ui_queue.get_nowait()
                    kind = evt[0]
                    if kind == "quit":
                        _shutdown_tk()
                        return
                    if kind == "expand":
                        if not ui_state["expanded"]:
                            set_expanded(True)
                    elif kind == "sync_mute":
                        mute_btn.configure(text="🔇" if evt[1] else "🔊")
                    elif kind == "set_sessions":
                        ui_state["sessions"] = list(evt[1] or [])
                        ui_state["active_session_id"] = str(evt[2] or "")
                        if ui_state["history_open"]:
                            _render_sessions_panel()
                    elif kind == "load_transcript":
                        msgs = evt[1] or []
                        title = str(evt[2] or "").strip()
                        _clear_transcript(f"Loaded chat: {title}" if title else "Synced chat loaded.")
                        for m in msgs:
                            _append_chat_line(str(m.get("role") or "assistant"), str(m.get("content") or ""))
                    elif kind == "add_attachment":
                        att = evt[1]
                        if isinstance(att, dict) and len(ui_state["attachments"]) < 4:
                            ui_state["attachments"].append(att)
                            _render_attachments()
                    elif kind == "append_chat":
                        _append_chat_line(evt[1], evt[2])
                    elif kind == "begin_stream":
                        ui_state["streaming"] = True
                        ui_state["stream_chars"] = []
                        chat_box.configure(state="normal")
                        if chat_box.index("end-1c") != "1.0":
                            chat_box.insert("end", "\n")
                        chat_box.insert("end", "ALFRED\n", "bot_lbl")
                        chat_box.mark_set("stream_start", "end-1c")
                        chat_box.mark_gravity("stream_start", "left")
                        chat_box.see("end")
                        chat_box.configure(state="disabled")
                    elif kind == "stream_token":
                        delta = evt[1]
                        ui_state["stream_chars"].append(delta)
                        chat_box.configure(state="normal")
                        chat_box.insert("end", delta, "bot_txt")
                        chat_box.see("end")
                        chat_box.configure(state="disabled")
                    elif kind == "end_stream":
                        ui_state["streaming"] = False
                        rendered = (evt[1] or "".join(ui_state["stream_chars"])).strip()
                        chat_box.configure(state="normal")
                        try:
                            chat_box.delete("stream_start", "end-1c")
                        except Exception:
                            pass
                        if rendered:
                            _render_markdown_into_chat(rendered)
                        chat_box.see("end")
                        chat_box.configure(state="disabled")
                        ui_state["stream_chars"] = []
                    elif kind == "state":
                        _, st, txt, pending = evt
                        low = (st or "online").strip().lower()
                        ui_state["state"] = low
                        dot_col, accent, pill_bg, lbl, sub = _PALETTE.get(low, _PALETTE["online"])
                        mini_dot.configure(fg=dot_col)
                        badge_lbl.configure(text=lbl, fg=accent, bg=pill_bg)
                        status_sub.configure(text=(txt[:44] if txt else sub), fg=dot_col)
                        for b in (stop_gen_btn, stop_btn, yes_btn, no_btn):
                            b.pack_forget()
                        if pending:
                            yes_btn.pack(side="left", padx=(0, 4))
                            no_btn.pack(side="left", padx=(0, 4))
                        elif low in ("thinking", "working"):
                            stop_gen_btn.pack(side="left", padx=(0, 4))
                        elif low == "speaking":
                            stop_btn.pack(side="left", padx=(0, 4))
            except queue.Empty:
                pass

            ui_state["tick"] += 1
            if ui_state["expanded"]:
                draw_duck(header_duck, w_scale=0.58, y_off=2)
            else:
                draw_duck(compact_duck, w_scale=0.95, y_off=2)
            after_ref["id"] = root.after(45, pump)

        draw_duck(compact_duck, w_scale=0.95, y_off=2)
        after_ref["id"] = root.after(45, pump)
        self._ready.set()
        try:
            root.mainloop()
        except Exception:
            pass
        finally:
            for child_lst in (ui_state.get("chat_widgets", []),):
                for w in child_lst:
                    try:
                        w.destroy()
                    except Exception:
                        pass
                child_lst.clear()
            try:
                root.destroy()
            except Exception:
                pass
