import io
import os
import shutil
import socket
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import brain
import config
import hud
import jarvis
import jarvis_features
import tools
import website_analyzer


def test_deep_website_crawler_subpages_budget_and_ssrf(monkeypatch):
    home_html = """<!doctype html>
    <html>
    <head>
      <title>Acme Studio — Modern Product Design</title>
      <meta name="description" content="Design systems and fast web apps." />
      <meta name="theme-color" content="#0B111E" />
      <link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@600&display=swap" rel="stylesheet" />
      <style>body { color: #0B111E; background: #F8FAFC; } .cta { color: #FACC15; }</style>
    </head>
    <body>
      <nav>
        <a href="/pricing">Pricing</a>
        <a href="/features">Features</a>
        <a href="https://external-other.example.com/skip">External</a>
      </nav>
      <h1>Build Stunning Apps Faster</h1>
      <h2>Our Capabilities</h2>
      <button>Start Free Trial</button>
      <script src="/_next/static/chunk.js"></script>
    </body>
    </html>"""

    pricing_html = """<!doctype html>
    <html><head><title>Acme Pricing</title></head>
    <body><h1>Simple Pricing</h1><h2>Pro Plan</h2><button>Choose Pro</button></body></html>"""

    features_html = """<!doctype html>
    <html><head><title>Acme Features</title></head>
    <body><h1>Workflow Engine</h1><h2>Realtime Sync</h2><p>Instant collaboration across teams.</p></body></html>"""

    # Mock DNS resolution for test host to a public IP and mock requests.get responses
    monkeypatch.setattr(
        website_analyzer.socket,
        "getaddrinfo",
        lambda host, port=None, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )

    fetched_urls: list[str] = []

    class _FakeResp:
        def __init__(self, url: str, body: str):
            self.url = url
            self.status_code = 200
            self.headers = {"Content-Type": "text/html; charset=utf-8"}
            self.encoding = "utf-8"
            self._raw = body.encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def close(self):
            return None

        def iter_content(self, chunk_size: int = 32768):
            yield self._raw

    def fake_get(url: str, **kwargs):
        fetched_urls.append(url)
        if url.endswith("/pricing"):
            return _FakeResp(url, pricing_html)
        if url.endswith("/features"):
            return _FakeResp(url, features_html)
        return _FakeResp("https://acme-studio.example", home_html)

    monkeypatch.setattr(website_analyzer.requests, "get", fake_get)

    deep = website_analyzer.fetch_deep_website_analysis(
        "https://acme-studio.example",
        max_subpages=2,
        timeout=3.0,
        total_budget_sec=5.0,
    )
    assert deep["title"] == "Acme Studio — Modern Product Design"
    assert "Space Grotesk" in deep["fonts"]
    assert "Next.js" in deep["tech_hints"]
    assert len(deep.get("subpages", [])) == 2
    sub_urls = [s["url"] for s in deep["subpages"]]
    assert "https://acme-studio.example/pricing" in sub_urls
    assert "https://acme-studio.example/features" in sub_urls
    assert not any("external-other" in u for u in fetched_urls)

    note = website_analyzer.format_website_inspection_note(deep)
    assert "Key Subpages Inspected" in note
    assert "Acme Pricing" in note
    assert "Workflow Engine" in note

    # Slow subpages respect wall-clock budget safely without hanging
    def slow_fetcher(url: str, timeout: float = 4.0) -> dict:
        if "/pricing" in url or "/features" in url:
            time.sleep(0.35)
            return {"final_url": url, "title": "Slow Page", "headings": [], "ctas": [], "body_excerpt": ""}
        return {
            "final_url": "https://acme-studio.example",
            "domain": "acme-studio.example",
            "title": "Acme Studio",
            "subpage_links": [
                "https://acme-studio.example/pricing",
                "https://acme-studio.example/features",
            ],
            "headings": ["H1: Acme"],
            "ctas": ["Go"],
            "fonts": [],
            "colors": [],
            "tech_hints": [],
            "nav_items": [],
            "forms": [],
            "body_excerpt": "Fast root page.",
            "spa_js_rendered": False,
        }

    t0 = time.monotonic()
    bounded = website_analyzer.fetch_deep_website_analysis(
        "https://acme-studio.example",
        max_subpages=2,
        total_budget_sec=0.12,
        fetcher=slow_fetcher,
    )
    assert (time.monotonic() - t0) < 1.0
    assert bounded["title"] == "Acme Studio"

    # SSRF still blocks internal addresses
    blocked = website_analyzer.fetch_deep_website_analysis("http://127.0.0.1:8000")
    assert "error" in blocked


def test_build_website_project_safe_scaffolding_and_tool_routing(monkeypatch):
    repo_root = Path(__file__).resolve().parents[1]
    sandbox_root = repo_root / f"_pytest_site_tmp_{uuid.uuid4().hex[:8]}"
    sandbox_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(config, "TOOL_ROOTS", [str(sandbox_root.resolve())])

    try:
        # Traversal and out-of-root locations must be rejected cleanly
        bad_slug = tools.execute_tool(
            "build_website_project",
            {"project_name": "../../evil", "index_html": "<h1>Nope</h1>", "base_dir": str(sandbox_root)},
        )
        assert "error" in bad_slug

        bad_dir = tools.execute_tool(
            "build_website_project",
            {"project_name": "safe-site", "index_html": "<h1>Nope</h1>", "base_dir": "C:\\Windows\\System32"},
        )
        assert "error" in bad_dir

        ok_res = tools.execute_tool(
            "build_website_project",
            {
                "project_name": "Yas Studio!",
                "index_html": "<!doctype html><html><body><h1>Yas Studio</h1></body></html>",
                "styles_css": "body { background: #0B111E; color: #F8FAFC; }",
                "app_js": "console.log('ready');",
                "base_dir": str(sandbox_root),
                "open_preview": False,
            },
        )
        assert ok_res["ok"] is True
        proj_dir = Path(ok_res["project_dir"])
        assert proj_dir.name == "Yas-Studio"
        assert (proj_dir / "index.html").read_text(encoding="utf-8").startswith("<!doctype html>")
        assert "#0B111E" in (proj_dir / "styles.css").read_text(encoding="utf-8")
        assert "console.log" in (proj_dir / "app.js").read_text(encoding="utf-8")
        assert ok_res["preview_url"].startswith("file://")
    finally:
        shutil.rmtree(sandbox_root, ignore_errors=True)

    # Tool scoping routes website builder selectively while keeping Chrome profile query bounded <= 10
    sel_build = brain._select_tools_for_prompt(
        "build and create a modern landing page html css website with preview", []
    )
    assert "build_website_project" in sel_build
    sel_chrome = brain._select_tools_for_prompt(
        "open google chrome select one of the profiles and open gmail", []
    )
    assert len(sel_chrome) <= 10


def test_hud_attachments_sessions_stop_gen_and_tk_smoke(tmp_path):
    null_h = hud.NullHud()
    null_h.set_sessions([{"session_id": "s1", "title": "Test", "message_count": 2}], "s1")
    null_h.load_transcript([{"role": "user", "content": "Hi"}], "Test")
    null_h.add_attachment({"name": "a.txt", "mime_type": "text/plain", "text_content": "abc"})
    assert null_h.poll_input_payload() is None
    assert null_h.poll_stop_generation() is False

    # Attachment loader checks: sensitive block, code/text, image compression
    env_file = tmp_path / ".env"
    env_file.write_text("SECRET=123", encoding="utf-8")
    att_bad, err_bad = hud.load_attachment_from_path(str(env_file))
    assert att_bad is None
    assert "Blocked" in err_bad

    py_file = tmp_path / "sample.py"
    py_file.write_text("def hello():\n    return 42\n", encoding="utf-8")
    att_py, err_py = hud.load_attachment_from_path(str(py_file))
    assert err_py == ""
    assert att_py["name"] == "sample.py"
    assert att_py["text_content"].startswith("def hello")

    from PIL import Image

    img_path = tmp_path / "shot.png"
    Image.new("RGB", (64, 64), (20, 40, 80)).save(img_path)
    att_img, err_img = hud.load_attachment_from_path(str(img_path))
    assert err_img == ""
    assert att_img["mime_type"] == "image/png"
    assert len(att_img["data_base64"]) > 20

    # Queue compatibility on JarvisHud without needing display loop
    jh = hud.JarvisHud()
    jh._input_payload_events.put({"text": "Inspect this", "attachments": [att_py]})
    payload = jh.poll_input_payload()
    assert payload == {"text": "Inspect this", "attachments": [att_py]}

    jh._input_events.put("Plain input fallback")
    assert jh.poll_input_payload() == {"text": "Plain input fallback", "attachments": []}

    jh._stop_gen_event.set()
    assert jh.poll_stop_generation() is True
    assert jh.poll_stop_generation() is False

    # Live Tkinter HUD smoke check isolated in a dedicated subprocess so Tcl stays thread-clean
    import subprocess

    repo_root = str(Path(__file__).resolve().parents[1])
    smoke_code = (
        "import time, hud; "
        "h = hud.JarvisHud(initial_muted=True, start_expanded=True); "
        "h.start(); "
        "h.set_sessions([{'session_id': 'mob_1', 'title': 'Mobile Demo', 'message_count': 3}], 'mob_1'); "
        "h.add_attachment({'name': 'sample.py', 'mime_type': 'text/plain', 'text_content': 'x=1'}); "
        "h.begin_stream(); "
        "h.stream_token('## Heading\\nCheck https://example.com and `inline`.\\n'); "
        "h.end_stream('## Heading\\nCheck https://example.com and **bold** `inline`.\\n\\n```html\\n<h1>Hello Duck</h1>\\n```\\n'); "
        "h.load_transcript([{'role': 'user', 'content': 'Hi'}, {'role': 'assistant', 'content': 'Hello!'}], 'Mobile Demo'); "
        "time.sleep(0.25); "
        "assert not h.is_dismissed(); "
        "h.stop()"
    )
    proc = subprocess.run(
        [sys.executable, "-c", smoke_code],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 0, f"HUD smoke failed: {proc.stderr}"
    assert "Tcl_AsyncDelete" not in (proc.stderr or "")


def test_desktop_db_sync_and_multimodal_attachments(tmp_path, monkeypatch):
    db_mod = jarvis._backend_app_module("db")
    mm_mod = jarvis._backend_app_module("multimodal")
    monkeypatch.setattr(db_mod, "DB_PATH", str(tmp_path / "alfred_sync.db"))
    jarvis.HISTORY.clear()
    jarvis._ACTIVE_SESSION_ID[0] = ""

    sid = jarvis._save_turn_to_shared_db(
        "Analyze https://stripe.com",
        "Stripe uses clean cards and `#635BFF`.",
        session_id="mobile_session_42",
    )
    assert sid == "mobile_session_42"

    assert jarvis._switch_desktop_session("mobile_session_42") is True
    assert jarvis._ACTIVE_SESSION_ID[0] == "mobile_session_42"
    assert len(jarvis.HISTORY) == 2
    assert jarvis.HISTORY[0]["content"] == "Analyze https://stripe.com"
    assert jarvis.HISTORY[1]["role"] == "assistant"

    # Screen capture helper returns normalized JPEG attachment cleanly
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 40), (10, 20, 30)).save(buf, format="PNG")
    monkeypatch.setattr(jarvis_features, "capture_screen_for_vision", lambda: (True, buf.getvalue(), ""))
    screen_att, err = jarvis._build_screen_attachment()
    assert err == ""
    assert screen_att["mime_type"] == "image/jpeg"
    assert len(screen_att["data_base64"]) > 20

    # Multimodal HUD payload routes binary image through stream_with_attachments
    streamed_args = {}

    def fake_mm_stream(prompt, history, system_prompt, binary_parts, **kw):
        streamed_args["prompt"] = prompt
        streamed_args["binary_parts"] = binary_parts
        yield "The attached screen shows a dark UI."

    monkeypatch.setattr(mm_mod, "stream_with_attachments", fake_mm_stream)
    monkeypatch.setattr(jarvis.brain, "backend_name", lambda: "test-mm")

    ok = jarvis._process_user_input(
        "What is on this screen?",
        from_hud=True,
        silent_flag=[True],
        attachments=[screen_att],
    )
    assert ok is True
    assert "What is on this screen?" in streamed_args["prompt"]
    assert len(streamed_args["binary_parts"]) == 1
    assert "dark UI" in jarvis._LAST_FULL_REPLY[0]


def test_barge_in_stop_phrase_and_speak_interruption(monkeypatch):
    from contextlib import contextmanager

    assert jarvis.is_barge_stop_command("stop") is True
    assert jarvis.is_barge_stop_command("Hey Alfred, stop talking!") is True
    assert jarvis.is_barge_stop_command("please cancel") is True
    assert jarvis.is_barge_stop_command("stop sign on this website") is True  # starts with stop
    assert jarvis.is_barge_stop_command("the website explains stop signs") is False

    import threading

    voice_evt = threading.Event()

    @contextmanager
    def fake_guard(enabled: bool):
        yield voice_evt

    said_clips = []
    ack_spoken = []
    hud_chats = []
    monkeypatch.setattr(jarvis, "_barge_in_guard", fake_guard)
    monkeypatch.setattr(jarvis.tts, "prefetch", lambda text: type("Clip", (), {"text": text})())
    monkeypatch.setattr(
        jarvis,
        "speak_clip",
        lambda clip: (said_clips.append(clip.text), voice_evt.set(), jarvis.tts.stop_speaking()),
    )
    monkeypatch.setattr(jarvis.tts, "speak", lambda txt: ack_spoken.append(txt) or "edge-tts")
    monkeypatch.setattr(jarvis.HUD, "append_chat", lambda role, txt: hud_chats.append((role, txt)))
    monkeypatch.setattr(jarvis, "_remember_turn", lambda *a, **k: None)
    monkeypatch.setattr(jarvis.brain, "backend_name", lambda: "test")

    def long_stream(*a, **k):
        yield "First sentence plays. "
        yield "Second sentence also arrives. "
        yield "Third sentence should never play. "
        yield "Fourth sentence must be skipped."

    monkeypatch.setattr(jarvis.brain, "ask_stream", long_stream)
    jarvis.speak_brain_answer("tell me a long story")

    assert len(said_clips) == 1
    assert "As you say stop, I stopped it." in ack_spoken
    assert ("assistant", "As you say stop, I stopped it.") in hud_chats
    jarvis.tts.clear_stop()


def test_whatsapp_action_send_message_and_voice_call(monkeypatch):
    import desktop_control
    import pyautogui

    pasted = []
    pressed = []
    clicked_items = []

    fake_rect_cls = lambda l, t, r, b: type("Rect", (), {"left": l, "top": t, "right": r, "bottom": b})()

    search_controls = [
        {"name": "Search or start new chat", "type": "Edit", "automation_id": "SearchBox", "rect": fake_rect_cls(90, 80, 320, 120), "element": "search_el"},
    ]
    after_search_controls = [
        {"name": "Calls", "type": "Button", "automation_id": "", "rect": fake_rect_cls(10, 200, 60, 240), "element": "rail_calls"},
        {"name": "Mom", "type": "ListItem", "automation_id": "", "rect": fake_rect_cls(95, 160, 340, 210), "element": "mom_row"},
    ]
    chat_controls = [
        {"name": "Calls", "type": "Button", "automation_id": "", "rect": fake_rect_cls(10, 200, 60, 240), "element": "rail_calls"},
        {"name": "Search or start new chat", "type": "Edit", "automation_id": "SearchBox", "rect": fake_rect_cls(90, 80, 320, 120), "element": "search_el"},
        {"name": "Type a message", "type": "Edit", "automation_id": "InputBarTextBox", "rect": fake_rect_cls(420, 690, 1100, 740), "element": "msg_el"},
        {"name": "Voice call", "type": "Button", "automation_id": "AudioCallBtn", "rect": fake_rect_cls(1050, 60, 1090, 95), "element": "voice_btn"},
    ]

    scan_idx = {"n": 0}

    def fake_iter(hwnd, **kw):
        scan_idx["n"] += 1
        if scan_idx["n"] == 1:
            return search_controls
        if scan_idx["n"] == 2:
            return after_search_controls
        return chat_controls

    monkeypatch.setattr(desktop_control, "_focus_window", lambda q, wait_seconds=0: (True, 101, "WhatsApp", ""))
    monkeypatch.setattr(desktop_control, "_get_window_rect", lambda hwnd: (0, 0, 1200, 800))
    monkeypatch.setattr(desktop_control, "_iter_window_controls", fake_iter)
    monkeypatch.setattr(desktop_control, "_click_uia_match", lambda item: (clicked_items.append(item["element"]), True)[1])
    monkeypatch.setattr(desktop_control, "_paste_text_into_focused", lambda txt: pasted.append(txt))
    monkeypatch.setattr(pyautogui, "hotkey", lambda *a: None)
    monkeypatch.setattr(pyautogui, "press", lambda key: pressed.append(key))
    monkeypatch.setattr(desktop_control.time, "sleep", lambda _s: None)

    res = tools.execute_tool("whatsapp_action", {"contact": "Mom", "message": "Hi Mom", "action": "send_message"})
    assert res["status"] == "sent"
    assert "msg_el" in clicked_items
    assert pasted[-1] == "Hi Mom"
    assert "enter" in pressed

    # Test voice call clicks header Voice call button, never left Calls tab
    scan_idx["n"] = 0
    clicked_items.clear()
    call_res = tools.execute_tool("whatsapp_action", {"contact": "Mom", "action": "voice_call"})
    assert call_res["status"] == "started_voice_call"
    assert "voice_btn" in clicked_items
    assert "rail_calls" not in clicked_items

    # Sensitive message is blocked cleanly
    sec_res = tools.execute_tool("whatsapp_action", {"contact": "Mom", "message": "my password is 123", "action": "send_message"})
    assert "error" in sec_res and sec_res.get("blocked_inspect") is True

    # Tool scoping
    sel = brain._select_tools_for_prompt("call Mom on whatsapp and send hi", [])
    assert "whatsapp_action" in sel
    sel_chrome = brain._select_tools_for_prompt("open google chrome select one of the profiles and open gmail", [])
    assert len(sel_chrome) <= 10


def test_send_to_ide_agent_and_gemini_immediate_stream(monkeypatch):
    import json
    import desktop_control
    import pyautogui

    pasted = []
    pressed = []
    hotkeys = []
    clicked = []
    fake_rect_cls = lambda l, t, r, b: type("Rect", (), {"left": l, "top": t, "right": r, "bottom": b})()

    monkeypatch.setattr(desktop_control, "_focus_window", lambda q, wait_seconds=0: (True, 202, "AiApp - Antigravity IDE", ""))
    monkeypatch.setattr(desktop_control, "_get_window_rect", lambda hwnd: (0, 0, 1366, 768))
    monkeypatch.setattr(desktop_control, "_click_uia_match", lambda item: (clicked.append(item["name"]), True)[1])
    monkeypatch.setattr(desktop_control, "_paste_text_into_focused", lambda txt: pasted.append(txt))
    monkeypatch.setattr(desktop_control, "app_hotkey", lambda keys, window_query=None, wait_seconds=0: (hotkeys.append(keys), {"status": "ok", "keys": keys})[1])
    monkeypatch.setattr(pyautogui, "press", lambda key: pressed.append(key))
    monkeypatch.setattr(desktop_control.time, "sleep", lambda _s: None)

    # Case A: Electron exposes right-hand Agent composer via UIA -> clicks directly without toggling Ctrl+L
    monkeypatch.setattr(
        desktop_control,
        "_iter_window_controls",
        lambda hwnd, **kw: [
            {"name": "Ask anything", "type": "Edit", "automation_id": "agent-input", "rect": fake_rect_cls(900, 640, 1320, 710), "element": "ide_chat"},
        ],
    )
    res_uia = tools.execute_tool("send_to_ide_agent", {"message": "Hi", "ide": "antigravity", "submit": True})
    assert res_uia["status"] == "sent_to_agent"
    assert clicked == ["Ask anything"]
    assert hotkeys == []
    assert pasted[-1] == "Hi"
    assert "enter" in pressed

    # Case B: Electron exposes no UIA inputs -> sends ctrl+l and pastes Hi
    clicked.clear()
    pressed.clear()
    monkeypatch.setattr(desktop_control, "_iter_window_controls", lambda hwnd, **kw: [])
    res_hk = tools.execute_tool("send_to_ide_agent", {"message": "Hello", "ide": "antigravity", "submit": True})
    assert res_hk["status"] == "sent_to_agent"
    assert hotkeys == ["ctrl+l"]
    assert pasted[-1] == "Hello"
    assert "enter" in pressed

    assert "send_to_ide_agent" in brain._select_tools_for_prompt("open antigravity and write Hi in message box", [])

    # Multi-round Gemini stream yields Chunk 1 immediately without buffering Chunk 2
    seen_order = []

    class ProgressiveSSE:
        def raise_for_status(self):
            return None

        def iter_lines(self):
            seen_order.append("read_1")
            yield f'data: {json.dumps({"candidates": [{"content": {"parts": [{"text": "First chunk "}]}}]})}'.encode("utf-8")
            seen_order.append("read_2")
            yield f'data: {json.dumps({"candidates": [{"content": {"parts": [{"text": "Second chunk."}]}}]})}'.encode("utf-8")

        def close(self):
            seen_order.append("closed")

    monkeypatch.setattr(brain, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(config, "TOOLS_ENABLED", True)
    monkeypatch.setattr(brain.requests, "post", lambda *a, **k: ProgressiveSSE())

    gen = brain._chat_gemini_stream("hello fast", [], max_tool_rounds=4)
    first = next(gen)
    assert first == "First chunk "
    assert seen_order == ["read_1"]  # Truly streamed BEFORE line 2 was even consumed!
    rest = list(gen)
    assert rest == ["Second chunk."]
    assert "closed" in seen_order



def test_voice_barge_in_stop_phrase_and_exact_ack(monkeypatch):
    from contextlib import contextmanager
    import threading

    assert jarvis.is_barge_stop_command("stop") is True
    assert jarvis.is_barge_stop_command("Alfred, stop talking!") is True
    assert jarvis.is_barge_stop_command("hey alfred cancel") is True
    assert jarvis.is_barge_stop_command("be quiet") is True
    assert jarvis.is_barge_stop_command("Here is the layout of the website.") is False
    assert jarvis.is_barge_stop_command("Can you analyze stripe.com?") is False

    voice_evt = threading.Event()
    spoken_clips: list[str] = []
    ack_tts: list[str] = []
    hud_chats: list[tuple[str, str]] = []

    @contextmanager
    def fake_barge_guard(enabled: bool):
        yield voice_evt

    monkeypatch.setattr(jarvis, "_barge_in_guard", fake_barge_guard)
    monkeypatch.setattr(jarvis.tts, "prefetch", lambda txt: type("Clip", (), {"text": txt})())

    def fake_speak_clip(clip):
        spoken_clips.append(clip.text)
        # Simulate user saying "stop" right as Alfred finishes sentence #1
        voice_evt.set()
        jarvis.tts.stop_speaking()

    monkeypatch.setattr(jarvis, "speak_clip", fake_speak_clip)
    monkeypatch.setattr(jarvis.tts, "speak", lambda txt: ack_tts.append(txt) or "edge-tts")
    monkeypatch.setattr(jarvis.HUD, "append_chat", lambda role, txt: hud_chats.append((role, txt)))
    monkeypatch.setattr(jarvis, "_remember_turn", lambda *a, **k: None)
    monkeypatch.setattr(jarvis.brain, "backend_name", lambda: "test")

    def long_stream(*args, **kwargs):
        yield "Sentence one explains the hero section. "
        yield "Sentence two explains pricing cards. "
        yield "Sentence three should never play aloud."

    monkeypatch.setattr(jarvis.brain, "ask_stream", long_stream)
    jarvis.speak_brain_answer("explain linear.app", speak_output=True)

    assert len(spoken_clips) == 1
    assert ack_tts == ["As you say stop, I stopped it."]
    assert ("assistant", "As you say stop, I stopped it.") in hud_chats
    jarvis.tts.clear_stop()


def test_whatsapp_action_send_call_and_safety(monkeypatch):
    import desktop_control
    import pyautogui

    class _Rect:
        def __init__(self, l, t, r, b):
            self.left, self.top, self.right, self.bottom = l, t, r, b

    pasted: list[str] = []
    pressed: list[str] = []
    clicked: list[str] = []

    fake_controls = [
        {"name": "Search or start new chat", "type": "Edit", "automation_id": "SearchBox", "rect": _Rect(90, 60, 320, 95), "element": "search"},
        {"name": "Calls", "type": "Button", "automation_id": "CallsTab", "rect": _Rect(15, 200, 60, 240), "element": "calls_tab"},
        {"name": "Amma", "type": "ListItem", "automation_id": "ChatRow1", "rect": _Rect(90, 140, 340, 200), "element": "chat_amma"},
        {"name": "Type a message", "type": "Edit", "automation_id": "InputBarTextBox", "rect": _Rect(380, 690, 1100, 740), "element": "composer"},
        {"name": "Voice call", "type": "Button", "automation_id": "VoiceCallBtn", "rect": _Rect(1080, 45, 1125, 85), "element": "voice_call"},
    ]

    monkeypatch.setattr(desktop_control, "_focus_window", lambda q, wait_seconds=0.0: (True, 1234, "WhatsApp", ""))
    monkeypatch.setattr(desktop_control, "_get_window_rect", lambda hwnd: (0, 0, 1200, 780))
    monkeypatch.setattr(desktop_control, "_iter_window_controls", lambda hwnd, **kw: fake_controls)
    monkeypatch.setattr(desktop_control, "_click_uia_match", lambda item: clicked.append(item["name"]) or True)
    monkeypatch.setattr(desktop_control, "_paste_text_into_focused", lambda txt: pasted.append(txt))
    monkeypatch.setattr(pyautogui, "press", lambda key: pressed.append(key))
    monkeypatch.setattr(pyautogui, "hotkey", lambda *keys: None)

    res_send = tools.execute_tool("whatsapp_action", {"contact": "Amma", "message": "Hi Mom", "action": "send_message"})
    assert res_send["status"] == "sent"
    assert pasted == ["Amma", "Hi Mom"]
    assert "Amma" in clicked
    assert "Type a message" in clicked
    assert "enter" in pressed

    clicked.clear()
    res_call = tools.execute_tool("whatsapp_action", {"contact": "Amma", "action": "voice_call"})
    assert res_call["status"] == "started_voice_call"
    assert "Voice call" in clicked
    assert "Calls" not in clicked

    blocked = tools.execute_tool("whatsapp_action", {"contact": "Amma", "message": "my password is 1234", "action": "send_message"})
    assert blocked.get("blocked_inspect") is True


def test_send_to_ide_agent_and_tool_scoping(monkeypatch):
    import desktop_control
    import pyautogui

    class _Rect:
        def __init__(self, l, t, r, b):
            self.left, self.top, self.right, self.bottom = l, t, r, b

    pasted: list[str] = []
    pressed: list[str] = []
    hotkeys: list[str] = []

    monkeypatch.setattr(desktop_control, "_focus_window", lambda q, wait_seconds=0.0: (True, 5678, "Alfred - Antigravity IDE", ""))
    monkeypatch.setattr(desktop_control, "_get_window_rect", lambda hwnd: (0, 0, 1366, 768))
    monkeypatch.setattr(desktop_control, "_paste_text_into_focused", lambda txt: pasted.append(txt))
    monkeypatch.setattr(pyautogui, "press", lambda key: pressed.append(key))

    # Case A: Electron exposes bottom-right Agent chat box in UIA
    monkeypatch.setattr(
        desktop_control,
        "_iter_window_controls",
        lambda hwnd, **kw: [
            {"name": "Ask anything", "type": "Edit", "automation_id": "agentInput", "rect": _Rect(960, 620, 1330, 700), "element": "ag"}
        ],
    )
    monkeypatch.setattr(desktop_control, "_click_uia_match", lambda item: True)
    res_uia = tools.execute_tool("send_to_ide_agent", {"message": "Hi", "ide": "antigravity", "submit": True})
    assert res_uia["status"] == "sent_to_agent"
    assert res_uia["focused_via"].startswith("uia:")
    assert pasted[-1] == "Hi"
    assert pressed[-1] == "enter"

    # Case B: Electron hides UIA DOM -> falls back cleanly to Ctrl+L shortcut
    monkeypatch.setattr(desktop_control, "_iter_window_controls", lambda hwnd, **kw: [])
    monkeypatch.setattr(desktop_control, "app_hotkey", lambda keys, **kw: hotkeys.append(keys) or {"status": "ok", "keys": keys})
    res_hk = tools.execute_tool("send_to_ide_agent", {"message": "Hello", "ide": "antigravity", "submit": True})
    assert res_hk["status"] == "sent_to_agent"
    assert "ctrl+l" in hotkeys
    assert pasted[-1] == "Hello"

    # Prompt routing checks
    sel_ide = brain._select_tools_for_prompt("open antigravity and write Hi in chat box", [])
    assert "send_to_ide_agent" in sel_ide
    sel_wa = brain._select_tools_for_prompt("send Hi to Mom on whatsapp and voice call her", [])
    assert "whatsapp_action" in sel_wa
    sel_chrome = brain._select_tools_for_prompt("open google chrome select one of the profiles and open gmail", [])
    assert len(sel_chrome) <= 10


def test_gemini_multi_round_streams_tokens_immediately(monkeypatch):
    import json
    from unittest.mock import patch

    events: list[str] = []

    class _LazySSEResp:
        def raise_for_status(self):
            return None

        def iter_lines(self):
            events.append("yield_chunk_1")
            yield ("data: " + json.dumps({"candidates": [{"content": {"parts": [{"text": "First "}]} }]})).encode("utf-8")
            events.append("yield_chunk_2")
            yield ("data: " + json.dumps({"candidates": [{"content": {"parts": [{"text": "Second."}]}}]})).encode("utf-8")

    monkeypatch.setattr(brain, "GEMINI_API_KEY", "test-key")
    with patch("brain.requests.post", return_value=_LazySSEResp()):
        gen = brain._chat_gemini_stream("hello", [], max_tool_rounds=4)
        first = next(gen)
        # First chunk MUST arrive before chunk 2 is even iterated!
        assert first == "First "
        assert events == ["yield_chunk_1"]
        second = next(gen)
        assert second == "Second."
        assert events == ["yield_chunk_1", "yield_chunk_2"]


def test_barge_in_stop_phrase_and_speak_interruption(monkeypatch):
    # Recognizes explicit voice interrupt commands cleanly while ignoring normal prose
    assert jarvis.is_barge_stop_command("stop") is True
    assert jarvis.is_barge_stop_command("Alfred stop talking!") is True
    assert jarvis.is_barge_stop_command("please be quiet") is True
    assert jarvis.is_barge_stop_command("the stop sign is red and bright") is False

    import contextlib
    import threading

    voice_evt = threading.Event()

    @contextlib.contextmanager
    def fake_barge_guard(enabled: bool):
        yield voice_evt

    spoken_clips = []
    ack_calls = []
    hud_chats = []

    class _RecHud(hud.NullHud):
        def append_chat(self, role: str, text: str) -> None:
            hud_chats.append((role, text))

    monkeypatch.setattr(jarvis, "HUD", _RecHud())
    monkeypatch.setattr(jarvis, "_barge_in_guard", fake_barge_guard)
    monkeypatch.setattr(jarvis, "_remember_turn", lambda *a, **k: None)
    monkeypatch.setattr(jarvis.brain, "backend_name", lambda: "test")
    monkeypatch.setattr(jarvis.tts, "prefetch", lambda txt: type("C", (), {"text": txt})())
    monkeypatch.setattr(jarvis.tts, "speak", lambda txt: ack_calls.append(txt))

    def fake_speak_clip(clip):
        spoken_clips.append(clip.text)
        # Simulate user saying "stop" right after sentence 1 starts playing
        voice_evt.set()
        jarvis.tts.stop_speaking()

    monkeypatch.setattr(jarvis, "speak_clip", fake_speak_clip)

    def long_stream(*a, **k):
        yield "Sentence one about websites. "
        yield "Sentence two never spoken aloud. "
        yield "Sentence three also skipped."

    monkeypatch.setattr(jarvis.brain, "ask_stream", long_stream)
    jarvis.speak_brain_answer("tell me a long story")

    assert spoken_clips == ["Sentence one about websites."]
    assert ack_calls == ["As you say stop, I stopped it."]
    assert ("assistant", "As you say stop, I stopped it.") in hud_chats


def test_whatsapp_action_send_message_and_calls(monkeypatch):
    import desktop_control
    import types

    class _Rect:
        def __init__(self, l, t, r, b):
            self.left, self.top, self.right, self.bottom = l, t, r, b

    pasted = []
    pressed = []
    clicked = []
    scan_idx = {"n": 0}

    monkeypatch.setattr(desktop_control, "_focus_window", lambda q=None, wait_seconds=0.0: (True, 123, "WhatsApp", ""))
    monkeypatch.setattr(desktop_control, "_get_window_rect", lambda hwnd: (0, 0, 1200, 800))
    monkeypatch.setattr(desktop_control, "_paste_text_into_focused", lambda t: pasted.append(t))
    monkeypatch.setattr(desktop_control, "app_hotkey", lambda k, **kw: {"status": "ok", "keys": k})
    monkeypatch.setattr(desktop_control.time, "sleep", lambda _s: None)
    monkeypatch.setitem(sys.modules, "pyautogui", types.SimpleNamespace(
        press=lambda k: pressed.append(k),
        hotkey=lambda *a: None,
        click=lambda x, y: clicked.append(("xy", x, y)),
    ))

    def fake_controls(hwnd, **kw):
        scan_idx["n"] += 1
        n = scan_idx["n"]
        if n == 1:
            return [{"name": "Search or start new chat", "type": "Edit", "automation_id": "SearchBox", "rect": _Rect(90, 60, 350, 95)}]
        if n == 2:
            return [
                {"name": "Calls", "type": "Button", "automation_id": "NavCalls", "rect": _Rect(10, 200, 50, 240)},
                {"name": "Mom", "type": "ListItem", "automation_id": "ChatMom", "rect": _Rect(95, 160, 360, 220)},
            ]
        return [
            {"name": "Search or start new chat", "type": "Edit", "automation_id": "SearchBox", "rect": _Rect(90, 60, 350, 95)},
            {"name": "Type a message", "type": "Edit", "automation_id": "InputBar", "rect": _Rect(450, 720, 1080, 770)},
            {"name": "Calls", "type": "Button", "automation_id": "NavCalls", "rect": _Rect(10, 200, 50, 240)},
            {"name": "Voice call", "type": "Button", "automation_id": "AudioCallBtn", "rect": _Rect(1050, 40, 1090, 80)},
            {"name": "Video call", "type": "Button", "automation_id": "VideoCallBtn", "rect": _Rect(1000, 40, 1040, 80)},
        ]

    monkeypatch.setattr(desktop_control, "_iter_window_controls", fake_controls)
    monkeypatch.setattr(desktop_control, "_click_uia_match", lambda item: (clicked.append(item["name"]), True)[1])

    # 1) Send WhatsApp message
    res_msg = tools.execute_tool("whatsapp_action", {"contact": "Mom", "message": "Reached home!", "action": "send_message"})
    assert res_msg["status"] == "sent"
    assert pasted == ["Mom", "Reached home!"]
    assert "Type a message" in clicked
    assert "enter" in pressed

    # 2) Start WhatsApp voice call (must hit header "Voice call", NEVER left nav "Calls")
    scan_idx["n"] = 0
    clicked.clear()
    res_call = tools.execute_tool("whatsapp_action", {"contact": "Mom", "action": "voice_call"})
    assert res_call["status"] == "started_voice_call"
    assert res_call["button"] == "Voice call"
    assert "Calls" not in clicked

    # 3) Sensitive block + tool scoping check
    res_sec = tools.execute_tool("whatsapp_action", {"contact": "Mom", "message": "my password is secret", "action": "send_message"})
    assert res_sec["blocked_inspect"] is True
    assert "whatsapp_action" in brain._select_tools_for_prompt("send Hi to Mom on whatsapp and call her", [])
    assert len(brain._select_tools_for_prompt("open google chrome select one of the profiles and open gmail", [])) <= 10


def test_send_to_ide_agent_and_gemini_live_streaming(monkeypatch):
    import desktop_control
    import types
    import json

    class _Rect:
        def __init__(self, l, t, r, b):
            self.left, self.top, self.right, self.bottom = l, t, r, b

    pasted = []
    pressed = []
    hotkeys = []
    clicked = []

    monkeypatch.setattr(desktop_control, "_focus_window", lambda q=None, wait_seconds=0.0: (True, 456, "AiApp - Antigravity IDE", ""))
    monkeypatch.setattr(desktop_control, "_get_window_rect", lambda hwnd: (0, 0, 1366, 768))
    monkeypatch.setattr(desktop_control, "_paste_text_into_focused", lambda t: pasted.append(t))
    monkeypatch.setattr(desktop_control, "app_hotkey", lambda k, **kw: (hotkeys.append(k), {"status": "ok", "keys": k})[1])
    monkeypatch.setattr(desktop_control.time, "sleep", lambda _s: None)
    monkeypatch.setitem(sys.modules, "pyautogui", types.SimpleNamespace(press=lambda k: pressed.append(k), hotkey=lambda *a: None))
    monkeypatch.setattr(desktop_control, "_click_uia_match", lambda item: (clicked.append(item["name"]), True)[1])

    # Case A: Electron does not expose UIA controls -> falls back cleanly to Ctrl+L + paste + Enter
    monkeypatch.setattr(desktop_control, "_iter_window_controls", lambda hwnd, **kw: [])
    res_hotkey = tools.execute_tool("send_to_ide_agent", {"message": "Hi", "ide": "antigravity", "submit": True})
    assert res_hotkey["status"] == "sent_to_agent"
    assert hotkeys == ["ctrl+l"]
    assert pasted == ["Hi"]
    assert pressed == ["enter"]

    # Case B: UIA exposes right-panel agent box -> clicks directly WITHOUT toggling Ctrl+L
    hotkeys.clear()
    pasted.clear()
    pressed.clear()
    monkeypatch.setattr(
        desktop_control,
        "_iter_window_controls",
        lambda hwnd, **kw: [
            {"name": "Ask anything", "type": "Document", "automation_id": "agentInput", "rect": _Rect(920, 620, 1340, 720)}
        ],
    )
    res_uia = tools.execute_tool("send_to_ide_agent", {"message": "Hello", "ide": "antigravity", "submit": True})
    assert res_uia["status"] == "sent_to_agent"
    assert hotkeys == []
    assert "Ask anything" in clicked
    assert pasted == ["Hello"]

    # Routing picks send_to_ide_agent when user says "open the antigravity and write Hi"
    assert "send_to_ide_agent" in brain._select_tools_for_prompt("open the antigravity and write Hi", [])

    # Gemini multi-round SSE stream yields token 1 immediately before reading token 2
    monkeypatch.setattr(brain, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(config, "TOOLS_ENABLED", False)

    seen_events = []

    class _LazySSE:
        def raise_for_status(self):
            return None

        def iter_lines(self):
            seen_events.append("yield_chunk_1")
            yield f"data: {json.dumps({'candidates': [{'content': {'parts': [{'text': 'Fast first. '}]}}]})}".encode("utf-8")
            seen_events.append("yield_chunk_2")
            yield f"data: {json.dumps({'candidates': [{'content': {'parts': [{'text': 'Fast second.'}]}}]})}".encode("utf-8")

        def close(self):
            seen_events.append("closed")

    monkeypatch.setattr(brain.requests, "post", lambda *a, **k: _LazySSE())
    gen = brain._chat_gemini_stream("hi", [], max_tool_rounds=4)
    first = next(gen)
    assert first == "Fast first. "
    # Chunk 2 must NOT have been read yet before caller consumes token 2 (zero whole-response buffering!)
    assert seen_events == ["yield_chunk_1"]
    rest = list(gen)
    assert rest == ["Fast second."]
    assert "closed" in seen_events

