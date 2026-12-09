"""Tests for Jarvis desktop upgrades: security red-lines, Chrome tabs, hesitation tolerance, memory, and ambiguity confirmation."""

import os
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

import brain
import config
import jarvis
import tools


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(jarvis, "MEMORY_FILE", str(tmp_path / "mem.json"))
    monkeypatch.setattr(jarvis, "_REPO_MEMORY_FILE", str(tmp_path / "repo_mem.json"))
    monkeypatch.setattr(tools, "LOG_FILE", str(tmp_path / "tool_log.jsonl"))
    monkeypatch.setattr(config, "TOOLS_ENABLED", True)
    monkeypatch.setattr(config, "CONTROL_MODE", "assistant")
    jarvis.PENDING.update(
        action=None, tool=None, arg_hash=None, description=None, args={}, expires=0.0, wake_heard=False
    )
    jarvis.HISTORY.clear()
    yield


# ---------- Security: passwords, personal secrets, format & delete blocked ----------


@pytest.mark.parametrize("secret_name", [
    ".env",
    "C:\\Users\\acer\\.env.local",
    "C:\\Users\\acer\\passwords.txt",
    "C:\\Users\\acer\\.ssh\\id_rsa",
    "C:\\Users\\acer\\profile.json",
    "C:\\Users\\acer\\Login Data",
    "C:\\Users\\acer\\Cookies.sqlite",
    "D:\\backup_wallet.dat",
])
def test_sensitive_files_blocked_by_is_safe_path(secret_name):
    safe, _, reason = tools.is_safe_path(secret_name)
    assert safe is False
    assert reason


def test_search_files_skips_secrets_and_blocks_password_queries(monkeypatch):
    import shutil
    sandbox = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".test_search_sandbox")
    os.makedirs(sandbox, exist_ok=True)
    try:
        monkeypatch.setattr(config, "TOOL_ROOTS", [sandbox])
        with open(os.path.join(sandbox, "notes.txt"), "w", encoding="utf-8") as f:
            f.write("public")
        with open(os.path.join(sandbox, ".env"), "w", encoding="utf-8") as f:
            f.write("SECRET=123")
        with open(os.path.join(sandbox, "my_passwords.txt"), "w", encoding="utf-8") as f:
            f.write("pw=abc")

        res_pwd = tools.execute_tool("search_files", {"query": "password", "folder": sandbox})
        assert "error" in res_pwd

        res_all = tools.execute_tool("search_files", {"query": ".", "folder": sandbox})
        names = [m["name"] for m in res_all["matches"]]
        assert "notes.txt" in names
        assert ".env" not in names
        assert "my_passwords.txt" not in names
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


@pytest.mark.parametrize("cmd", [
    "show me my passwords",
    "open password manager",
    "read .env file",
    "disable windows defender",
    "open registry editor",
    "open credential manager",
])
def test_jarvis_refuses_security_and_credentials(cmd):
    reply = jarvis.handle_command(cmd, wake_heard=True)
    assert reply == "Not allowed to inspect."


@pytest.mark.parametrize("cmd", [
    "format drive c",
    "format my computer",
    "delete all files in downloads",
    "empty the recycle bin",
    "wipe disk d",
])
def test_jarvis_refuses_format_and_file_deletion(cmd):
    reply = jarvis.handle_command(cmd, wake_heard=True)
    assert reply
    assert "never delete" in reply.lower() or "format" in reply.lower()


def test_close_app_blocks_protected_system_processes():
    reply = jarvis.handle_command("close explorer", wake_heard=True)
    assert "cannot close" in reply.lower()
    res = tools.execute_tool("close_app", {"app_name": "csrss.exe", "confirmed": True})
    assert "error" in res


def test_list_open_windows_redacts_sensitive_titles(monkeypatch):
    w1 = MagicMock(title="Bitwarden Vault - Google Chrome")
    w2 = MagicMock(title="notes.txt - Notepad")
    fake_gw = types.SimpleNamespace(getAllWindows=lambda: [w1, w2])
    monkeypatch.setitem(sys.modules, "pygetwindow", fake_gw)

    res = tools.execute_tool("list_open_windows", {})
    assert "[Protected Window]" in res["windows"]
    assert "notes.txt - Notepad" in res["windows"]


# ---------- Jarvis PC control & Chrome tab management ----------


def test_assistant_mode_exposes_safe_pc_tools_without_destructive():
    decls = tools.get_gemini_declarations()[0]["function_declarations"]
    names = {d["name"] for d in decls}
    for expected in (
        "open_app", "close_app", "chrome_tab_control", "window_action",
        "media_volume_control", "search_files", "list_open_windows", "get_weather",
    ):
        assert expected in names


def test_chrome_tab_close_requires_confirmation_then_closes_matching_tab(monkeypatch):
    prompt = jarvis.handle_command("close youtube tab in chrome", wake_heard=True)
    assert "confirm" in prompt.lower()
    assert jarvis.PENDING["action"] == "close_chrome_tab"

    fake_win = MagicMock(title="Google Chrome", isMinimized=False, _hWnd=101)
    titles = iter(["GitHub - Google Chrome", "Lo-fi Beats - YouTube - Google Chrome"])
    hotkeys = []

    fake_gw = types.SimpleNamespace(getAllWindows=lambda: [fake_win])
    fake_win32 = types.SimpleNamespace(GetWindowText=lambda hwnd: next(titles, "Google Chrome"))
    fake_pag = types.SimpleNamespace(
        hotkey=lambda *keys: hotkeys.append(keys),
        screenshot=MagicMock(),
    )

    monkeypatch.setitem(sys.modules, "pygetwindow", fake_gw)
    monkeypatch.setitem(sys.modules, "win32gui", fake_win32)
    monkeypatch.setitem(sys.modules, "pyautogui", fake_pag)

    result = jarvis.handle_command("yes", wake_heard=True)
    assert "closed" in result.lower()
    assert "youtube" in result.lower()
    assert ("ctrl", "w") in hotkeys


def test_chrome_tab_blocks_password_or_private_urls():
    res1 = tools.execute_tool("chrome_tab_control", {"action": "open_url", "url": "chrome://settings/passwords"})
    assert "error" in res1
    res2 = tools.execute_tool("chrome_tab_control", {"action": "open_url", "url": "http://127.0.0.1:8000"})
    assert "error" in res2


def test_open_chrome_and_volume_controls_mocked(monkeypatch):
    with patch.object(tools.subprocess, "Popen") as popen:
        r_app = jarvis.handle_command("open chrome", wake_heard=True)
    assert "opening google chrome" in r_app.lower()
    popen.assert_called_once()
    assert popen.call_args[1]["shell"] is False

    key_calls = []
    fake_user32 = MagicMock()
    fake_user32.keybd_event = lambda vk, *a: key_calls.append(vk)
    fake_ctypes = types.SimpleNamespace(windll=types.SimpleNamespace(user32=fake_user32))
    with patch.dict(sys.modules, {"ctypes": fake_ctypes}):
        r_vol = jarvis.handle_command("volume up", wake_heard=True)
    assert "volume up" in r_vol.lower()
    assert 0xAF in key_calls


# ---------- Ambiguity & hesitation tolerance ----------


def test_ambiguous_bare_command_and_fuzzy_typo_ask_second_time():
    r_bare = jarvis.handle_command("close", wake_heard=True)
    assert "did you mean" in r_bare.lower()

    r_typo = jarvis.handle_command("opne spotfy", wake_heard=True)
    assert "confirm" in r_typo.lower()
    assert jarvis.PENDING["action"] == "confirmed_replay"


def test_hesitation_hangover_and_incomplete_stitching(monkeypatch):
    assert 1.2 <= config.SESSION_VAD_HANGOVER <= 2.5
    assert 1.4 <= config.SESSION_PAUSE_THRESHOLD <= 2.5
    assert config.SESSION_PHRASE_TIME_LIMIT >= 20.0

    # In-session listen applies SESSION_VAD_HANGOVER instead of 0.7s wake hangover
    captured = {}

    def fake_capture(rec, src, timeout, phrase_limit, hangover=None):
        captured["hangover"] = hangover
        return jarvis.vad.Capture(
            audio=jarvis.sr.AudioData(b"\x00" * 3200, 16000, 2),
            speech_start=0.1,
            speech_end=1.2,
            end_reason="speech_pause",
            elapsed=4.2,
            engine="webrtcvad",
        )

    rec = MagicMock()
    rec.pause_threshold = 1.1
    rec.non_speaking_duration = 0.5
    rec.dynamic_energy_threshold = False
    rec.energy_threshold = 800.0
    rec.recognize_google.return_value = "check battery"
    monkeypatch.setattr(jarvis, "_capture_phrase", fake_capture)
    jarvis.listen(rec, MagicMock(), always_on=True, phrase_limit=config.SESSION_PHRASE_TIME_LIMIT)
    assert captured["hangover"] == config.SESSION_VAD_HANGOVER

    # Incomplete sentence triggers continuation capture and joins cleanly
    assert jarvis._looks_incomplete_utterance("close the") is True
    assert jarvis._looks_incomplete_utterance("what time is it") is False


# ---------- Long-term memory protection & prompt injection ----------


def test_memory_saves_user_facts_rejects_secrets_and_injects_into_prompt():
    r_bad = jarvis.handle_command("remember my password is hunter2", wake_heard=True)
    assert "password" in r_bad.lower()
    r_id = jarvis.handle_command("remember my aadhaar number is 12345678", wake_heard=True)
    assert "never store" in r_id.lower()
    assert jarvis.load_memory() == []

    r_good = jarvis.handle_command("my name is Yas", wake_heard=True)
    assert "remember" in r_good.lower()
    prompt = jarvis._build_runtime_system_prompt()
    assert "my name is yas" in prompt.lower()

    r_forget = jarvis.handle_command("forget yas", wake_heard=True)
    assert "forgot" in r_forget.lower()
    assert jarvis.load_memory() == []


def test_legacy_memory_migration_filters_garble_and_secrets(tmp_path):
    import json
    repo_mem = tmp_path / "repo_mem.json"
    repo_mem.write_text(
        json.dumps([
            {"fact": "i like coffee", "time": "2026-11-23T18:58:30"},
            {"fact": "it forever can you", "time": "2026-11-24T16:11:24"},
            {"fact": "my password is secret", "time": "2026-11-25T10:00:00"},
        ]),
        encoding="utf-8",
    )
    migrated = jarvis.load_memory()
    facts = [m["fact"] for m in migrated]
    assert facts == ["i like coffee"]


def test_open_whatsapp_and_installed_apps_safely(monkeypatch):
    monkeypatch.setattr(tools, "_uri_scheme_registered", lambda uri: uri == "whatsapp:")
    opened = []
    monkeypatch.setattr(tools.os, "startfile", lambda target: opened.append(target))

    r1 = jarvis.handle_command("can you open the whatsapp application", wake_heard=True)
    assert "opening whatsapp" in r1.lower()
    assert opened == ["whatsapp:"]

    r_block = jarvis.handle_command("open credential manager", wake_heard=True)
    assert r_block == "Not allowed to inspect."
    r_block_tool = tools.execute_tool("open_app", {"app_name": "bitwarden"})
    assert "blocked" in r_block_tool["error"].lower()
    assert r_block_tool.get("blocked_inspect") is True

    # Unknown web name still opens the website rather than breaking web actions
    monkeypatch.setattr(tools, "has_installed_app", lambda _q: False)
    with patch.object(jarvis.webbrowser, "open") as wb:
        r_web = jarvis.handle_command("open youtube", wake_heard=True)
    assert "opening youtube.com" in r_web.lower()
    wb.assert_called_once_with("https://youtube.com")


def test_appsfolder_discovery_access_policy_and_strict_refusal(monkeypatch):
    monkeypatch.setattr(
        tools,
        "_discover_appsfolder_entries",
        lambda: [
            ("appsfolder", "com.qoder.app", "Qoder", False),
            ("exe", r"D:\Android Studio App\bin\studio64.exe", "Android Studio", False),
            ("exe", r"C:\Windows\regedit.exe", "Registry Editor", True),
        ],
    )
    monkeypatch.setattr(tools, "_scan_registry_app_paths", lambda: [])
    monkeypatch.setattr(tools, "_scan_lnk_roots", lambda: [])
    monkeypatch.setattr(tools, "_APP_INDEX_CACHE", {"ts": 0.0, "data": None})

    policy = jarvis.handle_command("which apps are allowed and not allowed to inspect", wake_heard=True)
    assert "allowed to access and inspect" in policy.lower()
    assert "not allowed to inspect" in policy.lower()
    assert "qoder" in policy.lower() or "android studio" in policy.lower()

    with patch.object(tools.subprocess, "Popen") as popen:
        r_open = jarvis.handle_command("open qoder", wake_heard=True)
    assert "opening qoder" in r_open.lower()
    popen.assert_called_once_with(["explorer.exe", r"shell:AppsFolder\com.qoder.app"], shell=False)


def test_modern_2026_knowledge_date_grounding_and_web_lookup(monkeypatch):
    import intelligence

    kind, _target = intelligence.classify_live_query("Why didn't you know GPT 6 Astra was invented?")
    assert kind == "volatile"

    prompt = jarvis._build_runtime_system_prompt("Tell me about GPT 6 Astra")
    assert "Today's real date is" in prompt
    assert "NEVER claim to be GPT-4" in prompt

    class FakeResp:
        def __init__(self, status_code=200, json_data=None, text=""):
            self.status_code = status_code
            self._json = json_data or {}
            self.text = text

        def json(self):
            return self._json

    rss_xml = (
        "<rss><channel><item>"
        "<title>OpenAI releases GPT-6 Astra with 1M context - TechNews</title>"
        "<pubDate>Fri, 27 Nov 2026 14:50:35 GMT</pubDate>"
        "</item></channel></rss>"
    )

    def fake_get(url, **kwargs):
        if "duckduckgo.com" in url:
            return FakeResp(200, json_data={})
        if "rest_v1/page/summary" in url:
            return FakeResp(404, json_data={})
        if "w/api.php" in url:
            return FakeResp(200, json_data={"query": {"search": []}})
        if "news.google.com/rss" in url:
            return FakeResp(200, text=rss_xml)
        return FakeResp(404)

    monkeypatch.setattr(tools.requests, "get", fake_get)
    res = tools.execute_tool("web_lookup", {"query": "GPT 6 Astra"})
    assert "GPT-6 Astra" in res["summary"]
    assert "GoogleNews" in res["source"]


def test_jarvis_extra_features_briefing_diagnostics_notes_and_volume(tmp_path, monkeypatch):
    import jarvis_features

    notes_path = str(tmp_path / "notes.md")
    monkeypatch.setattr(jarvis_features, "notes_file_path", lambda: notes_path)
    monkeypatch.setattr(jarvis_features, "get_network_status", lambda: {"online": True, "local_ip": "192.168.1.8"})

    r_note = jarvis.handle_command("take a note finish REST API testing", wake_heard=True)
    assert "saved note" in r_note.lower()
    r_bad_note = jarvis.handle_command("take a note my password is secret123", wake_heard=True)
    assert r_bad_note == "Not allowed to inspect."
    r_list = jarvis.handle_command("read my notes", wake_heard=True)
    assert "finish rest api testing" in r_list.lower()

    r_brief = jarvis.handle_command("give me a briefing", wake_heard=True)
    assert "online at 192.168.1.8" in r_brief.lower()
    assert "ram" in r_brief.lower()

    r_diag = jarvis.handle_command("system diagnostics", wake_heard=True)
    assert "local ip 192.168.1.8" in r_diag.lower()

    fake_user32 = MagicMock()
    fake_ctypes = types.SimpleNamespace(windll=types.SimpleNamespace(user32=fake_user32))
    with patch.dict(sys.modules, {"ctypes": fake_ctypes}):
        r_vol = jarvis.handle_command("set volume to 40%", wake_heard=True)
    assert "40 percent" in r_vol.lower()
    assert fake_user32.keybd_event.call_count > 0


def test_spoken_remember_questions_recall_instead_of_saving():
    r_empty = jarvis.handle_command("do you remember my name", wake_heard=True)
    assert "got it" not in r_empty.lower()
    assert jarvis.load_memory() == []

    jarvis.handle_command("my name is Mohammed Yasar", wake_heard=True)
    r_q1 = jarvis.handle_command("do you remember my name", wake_heard=True)
    assert "mohammed yasar" in r_q1.lower()
    r_q2 = jarvis.handle_command("i asked you a question do you remember my name or now", wake_heard=True)
    assert "mohammed yasar" in r_q2.lower()
    assert len(jarvis.load_memory()) == 1


def test_close_edge_unicode_batch_exclude_and_chrome_open_url(monkeypatch):
    w_edge = MagicMock(title="Gmail - Microsoft\u200b Edge", isMinimized=False, _hWnd=0)
    w_note = MagicMock(title="notes.txt - Notepad", isMinimized=False, _hWnd=0)
    w_chrome = MagicMock(title="Google Chrome", isMinimized=False, _hWnd=0)
    w_ag = MagicMock(title="Alfred - Antigravity IDE", isMinimized=False, _hWnd=0)
    fake_gw = types.SimpleNamespace(getAllWindows=lambda: [w_edge, w_note, w_chrome, w_ag])
    monkeypatch.setitem(sys.modules, "pygetwindow", fake_gw)

    # Single close strips zero-width space \u200b inside Microsoft Edge title
    r_edge = tools.execute_tool("close_app", {"app_name": "microsoft edge", "confirmed": True})
    assert r_edge["status"] == "closed"
    assert w_edge.close.called
    assert not w_chrome.close.called

    # Batch close with exclusions protects Chrome & Antigravity
    w_edge.close.reset_mock()
    r_batch = jarvis.handle_command(
        "yes close all applications except antigravity and google chrome",
        wake_heard=True,
    )
    assert "closed 2 window" in r_batch.lower()
    assert w_note.close.called and w_edge.close.called
    assert not w_chrome.close.called and not w_ag.close.called

    # chrome_tab_control(open_url) launches Chrome directly when installed (never Edge)
    monkeypatch.setattr(tools, "_resolve_app_executable", lambda _b: r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    with patch.object(tools.subprocess, "Popen") as popen:
        r_url = tools.execute_tool("chrome_tab_control", {"action": "open_url", "url": "https://mail.google.com"})
    assert r_url["browser"] == "Google Chrome"
    popen.assert_called_once_with([r"C:\Program Files\Google\Chrome\Application\chrome.exe", "https://mail.google.com"], shell=False)


def test_word_boundary_tool_scoping_and_voice_disappear_exit():
    import brain

    sel = brain._select_tools_for_prompt("open google chrome select one of the profiles and open gmail", [])
    assert len(sel) <= 10
    assert "open_app" in sel and "chrome_tab_control" in sel and "click_ui_element" in sel
    # 'profiles' must never accidentally match 'file' project tools
    assert "open_folder_in_ide" not in sel
    decls = brain._openai_tool_declarations(filter_names=sel, compact=True)
    import json
    assert len(json.dumps(decls)) < 4500

    assert jarvis.handle_command("disappear right now", wake_heard=True) == "__EXIT__"
    assert jarvis.handle_command("i told you to go to sleep mode", wake_heard=True) == "__EXIT__"


def test_desktop_website_analyzer_tool_prompt_and_fence_tts_handling(monkeypatch):
    import brain
    import website_analyzer

    # 1) Tool scoping picks analyze_website on URL / prompt requests and blocks private IPs
    sel = brain._select_tools_for_prompt("analyze https://linear.app and give me full build prompt", [])
    assert "analyze_website" in sel
    blocked = tools.execute_tool("analyze_website", {"url": "http://127.0.0.1:8000"})
    assert "error" in blocked

    # 2) Mock website analyzer -> formatted runtime prompt injects WEBSITE ANALYSIS & BUILD-PROMPT WORKFLOW
    monkeypatch.setattr(
        website_analyzer,
        "fetch_website_analysis",
        lambda url, timeout=6.0: {
            "final_url": "https://example-studio.com",
            "domain": "example-studio.com",
            "title": "Example Studio",
            "description": "Clean portfolio site.",
            "theme_color": "#111111",
            "fonts": ["Inter"],
            "colors": ["#111111", "#ffffff"],
            "tech_hints": ["Next.js", "Tailwind CSS"],
            "nav_items": ["Work", "About", "Contact"],
            "ctas": ["Get Started"],
            "forms": [],
            "headings": ["H1: Build Modern Sites"],
            "body_excerpt": "Minimal design studio landing page.",
            "spa_js_rendered": False,
        },
    )
    res = tools.execute_tool("analyze_website", {"url": "https://example-studio.com"})
    note = website_analyzer.format_website_inspection_note(res)
    sys_prompt = jarvis._build_runtime_system_prompt("analyze https://example-studio.com", live_note=note)
    assert "VERIFIED WEBSITE INSPECTION" in sys_prompt
    assert "WEBSITE ANALYSIS & BUILD-PROMPT WORKFLOW" in sys_prompt
    assert "Example Studio" in sys_prompt

    # 3) speak_brain_answer uses max_tokens=3072, skips reading ```markdown``` fence aloud cleanly, and stores full reply
    said = []
    seen_kwargs = {}
    monkeypatch.setattr(jarvis.tts, "prefetch", lambda text: type("Clip", (), {"text": text})())
    monkeypatch.setattr(jarvis, "speak_clip", lambda clip: said.append(clip.text))
    monkeypatch.setattr(jarvis, "_remember_turn", lambda *a, **k: None)
    monkeypatch.setattr(jarvis.brain, "backend_name", lambda: "test")

    def fake_stream(prompt, history=None, **kw):
        seen_kwargs.update(kw)
        yield "Here is the breakdown of Example Studio. "
        yield "\n\n```markdown\n# Build Prompt\nCreate dark minimalist portfolio with #111111.\n```\n"

    monkeypatch.setattr(jarvis.brain, "ask_stream", fake_stream)
    jarvis.speak_brain_answer("analyze https://example-studio.com and write prompt")

    assert seen_kwargs["max_tokens"] >= 3072
    assert any("Here is the breakdown" in line for line in said)
    assert not any("# Build Prompt" in line for line in said)
    assert "# Build Prompt" in jarvis._LAST_FULL_REPLY[0]

    # 4) _process_user_input handles /website shortcut cleanly without losing casing and supports /mute
    seen_prompts = []
    monkeypatch.setattr(
        jarvis,
        "answer_utterance",
        lambda txt, wake_heard=False, speak_output=True: (
            seen_prompts.append((txt, speak_output)) or "brain"
        ),
    )
    silent_flag = [False]
    assert jarvis._process_user_input("/mute", from_hud=True, silent_flag=silent_flag) is True
    assert silent_flag[0] is True
    assert jarvis._process_user_input(
        "/website https://Vercel.com/Templates", from_hud=True, silent_flag=silent_flag
    ) is True
    assert "https://Vercel.com/Templates" in seen_prompts[-1][0]
    assert seen_prompts[-1][1] is False

    # 5) Auto-memory semantic extractor blocks secrets and extracts safe preferences cleanly
    assert jarvis._auto_capture_memory_fact("my password is secret") is None
    assert jarvis._auto_capture_memory_fact("call me Yas") == "Call the user Yas"
    assert jarvis._auto_capture_memory_fact("I prefer concise Python code") == "User prefers concise Python code"
