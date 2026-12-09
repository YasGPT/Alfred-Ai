"""Unit tests for desktop_control.py and full workspace / UI tools (mocked, zero live UI side effects)."""

import os
import shutil
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

import config
import desktop_control
import jarvis
import tools


@pytest.fixture(autouse=True)
def workspace_sandbox():
    orig_mode = config.CONTROL_MODE
    orig_enabled = config.TOOLS_ENABLED
    orig_roots = list(config.TOOL_ROOTS)

    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sandbox = os.path.join(root_dir, ".test_desktop_sandbox")
    os.makedirs(sandbox, exist_ok=True)
    config.CONTROL_MODE = "assistant"
    config.TOOLS_ENABLED = True
    config.TOOL_ROOTS = [sandbox, os.path.expanduser("~"), "D:\\"]

    yield sandbox

    config.CONTROL_MODE = orig_mode
    config.TOOLS_ENABLED = orig_enabled
    config.TOOL_ROOTS = orig_roots
    if os.path.exists(sandbox):
        shutil.rmtree(sandbox, ignore_errors=True)


def test_browser_history_and_personal_secrets_are_blocked(workspace_sandbox):
    assert tools.is_sensitive_filename("C:\\Users\\acer\\Desktop\\History") is True
    assert tools.is_sensitive_filename("C:\\Users\\acer\\Desktop\\places.sqlite") is True

    r_hist = jarvis.handle_command("show me my browser search history", wake_heard=True)
    assert r_hist == "Not allowed to inspect."

    res_url = tools.execute_tool("chrome_tab_control", {"action": "open_url", "url": "https://myactivity.google.com"})
    assert "error" in res_url
    assert res_url.get("blocked_inspect") is True

    res_secret = tools.execute_tool("type_into_app", {"text": "my password is secret123", "window_query": "Notepad"})
    assert "blocked" in res_secret["error"].lower()
    assert res_secret.get("blocked_inspect") is True

    res_block_win = desktop_control.is_sensitive_window_title("History - Google Chrome")
    assert res_block_win is True


def test_create_folder_files_and_analyze_project_folder(workspace_sandbox):
    proj = os.path.join(workspace_sandbox, "YasPortfolio")
    r_mk = tools.execute_tool("create_folder", {"folder_path": proj})
    assert r_mk["status"] == "created"
    assert os.path.isdir(proj)

    r_w1 = tools.execute_tool("create_project_file", {
        "file_path": os.path.join(proj, "PROGRESS.md"),
        "content": "# Progress\n- Built hero and projects grid.\n",
    })
    assert r_w1["status"] == "written"

    # Blocks writing .env or secret files
    r_bad = tools.execute_tool("create_project_file", {
        "file_path": os.path.join(proj, ".env"),
        "content": "PORT=3000",
    })
    assert "error" in r_bad

    r_list = tools.execute_tool("list_directory", {"folder_path": proj})
    assert [x["name"] for x in r_list["items"]] == ["PROGRESS.md"]

    r_read = tools.execute_tool("read_project_file", {"file_path": os.path.join(proj, "PROGRESS.md")})
    assert "hero and projects grid" in r_read["content"]

    r_an = tools.execute_tool("analyze_project_folder", {"folder_path": proj})
    assert r_an["total_files_scanned"] == 1
    assert r_an["report_notes"][0]["file"] == "PROGRESS.md"


def test_inspect_click_and_type_into_app_mocked(monkeypatch):
    fake_win = MagicMock(title="WhatsApp", isMinimized=False, _hWnd=555)
    monkeypatch.setitem(
        sys.modules,
        "pygetwindow",
        types.SimpleNamespace(getAllWindows=lambda: [fake_win], getActiveWindow=lambda: fake_win),
    )

    invoke_pat = MagicMock()
    search_el = MagicMock()
    search_el.GetCurrentPattern.return_value = invoke_pat
    controls = [
        {"name": "Search or start new chat", "type": "Edit", "control_type_id": 50004, "automation_id": "SearchBox", "rect": None, "element": search_el},
        {"name": "Mohammed Yasar", "type": "Button", "control_type_id": 50000, "automation_id": "", "rect": None, "element": search_el},
    ]
    monkeypatch.setattr(desktop_control, "_iter_window_controls", lambda hwnd: controls)

    insp = tools.execute_tool("inspect_window_ui", {"window_query": "WhatsApp"})
    assert insp["window"] == "WhatsApp"
    assert insp["count"] == 2

    clicked = tools.execute_tool("click_ui_element", {"element_name": "Mohammed Yasar", "window_query": "WhatsApp"})
    assert clicked["status"] == "clicked"
    assert invoke_pat.Invoke.called

    # Voice direct click & folder creation routes
    r_click = jarvis.handle_command("click Mohammed Yasar in WhatsApp", wake_heard=True)
    assert "clicked" in r_click.lower()
    assert "whatsapp" in r_click.lower()

    # Destructive UI clicks are blocked
    blocked_click = tools.execute_tool("click_ui_element", {"element_name": "Clear browsing history", "window_query": "Chrome"})
    assert "blocked" in blocked_click["error"].lower()

    copied = []
    pressed = []
    hotkeys = []
    monkeypatch.setitem(sys.modules, "pyperclip", types.SimpleNamespace(copy=lambda t: copied.append(t)))
    monkeypatch.setitem(
        sys.modules,
        "pyautogui",
        types.SimpleNamespace(
            hotkey=lambda *k: hotkeys.append(k),
            press=lambda k: pressed.append(k),
            click=MagicMock(),
            write=MagicMock(),
        ),
    )

    typed = tools.execute_tool("type_into_app", {
        "text": "Yas",
        "window_query": "WhatsApp",
        "field_hint": "Search",
        "press_enter": True,
    })
    assert typed["status"] == "typed"
    assert copied == ["Yas"]
    assert ("ctrl", "a") in hotkeys
    assert ("ctrl", "v") in hotkeys
    assert pressed == ["backspace", "enter"]

    # Missing non-search field_hint must abort instead of blindly typing into wrong field
    copied.clear()
    err_missing = tools.execute_tool("type_into_app", {
        "text": "hello",
        "window_query": "WhatsApp",
        "field_hint": "Nonexistent Input",
    })
    assert "error" in err_missing
    assert copied == []

    # Pressing Enter into WhatsApp without field_hint refuses to prevent accidentally texting a name
    err_no_hint = tools.execute_tool("type_into_app", {
        "text": "Rilwan",
        "window_query": "WhatsApp",
        "press_enter": True,
    })
    assert "field_hint" in err_no_hint["error"]
    assert copied == []

    # Missing 'Search' field_hint safely uses Ctrl+F fallback and clears old query before pasting
    hotkeys.clear()
    err_search = tools.execute_tool("type_into_app", {
        "text": "Sanjay",
        "window_query": "WhatsApp",
        "field_hint": "Search bar",
        "press_enter": True,
    })
    assert err_search["status"] == "typed"
    assert ("ctrl", "f") in hotkeys
    assert ("ctrl", "a") in hotkeys
    assert copied == ["Sanjay"]


def test_open_folder_in_ide_creates_brief_and_launches_mocked(workspace_sandbox, monkeypatch):
    proj = os.path.join(workspace_sandbox, "YasPortfolio")
    monkeypatch.setattr(desktop_control, "_resolve_ide_exe", lambda ide: ("Antigravity IDE", "C:\\fake\\Antigravity IDE.exe"))
    monkeypatch.setattr(desktop_control, "_focus_window", lambda *a, **k: (True, 123, "YasPortfolio - Antigravity IDE", ""))
    monkeypatch.setattr(desktop_control, "app_hotkey", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(desktop_control, "type_into_app", lambda text, **k: {"status": "typed", "chars": len(text)})

    with patch.object(desktop_control.subprocess, "Popen") as popen:
        res = tools.execute_tool("open_folder_in_ide", {
            "folder_path": proj,
            "ide": "antigravity",
            "agent_prompt": "Create a modern personal portfolio website for Yas.",
        })

    assert res["status"] == "opened"
    assert res["ide"] == "Antigravity IDE"
    assert os.path.isfile(os.path.join(proj, "ALFRED_BRIEF.md"))
    popen.assert_called_once()
    assert popen.call_args[1]["shell"] is False
    assert "--new-window" in popen.call_args[0][0]


def test_open_antigravity_voice_and_ide_exe_lookup():
    with patch.object(tools.subprocess, "Popen") as popen:
        r_ag = jarvis.handle_command("open antigravity", wake_heard=True)
    assert "opening antigravity" in r_ag.lower()
    popen.assert_called_once()
    assert desktop_control._resolve_ide_exe("antigravity")[0] == "Antigravity IDE"
