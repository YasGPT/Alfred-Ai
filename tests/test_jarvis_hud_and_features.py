"""Unit tests for real Jarvis upgrades: TTS barge-in, timers, UIA tabs, screen vision guard, clipboard guard, routines, and HUD."""

import json
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

import brain
import config
import hud
import jarvis
import jarvis_features
import tools
import tts


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(jarvis, "MEMORY_FILE", str(tmp_path / "mem.json"))
    monkeypatch.setattr(jarvis, "_REPO_MEMORY_FILE", str(tmp_path / "repo_mem.json"))
    monkeypatch.setattr(tools, "LOG_FILE", str(tmp_path / "tool_log.jsonl"))
    monkeypatch.setattr(config, "TOOLS_ENABLED", True)
    monkeypatch.setattr(config, "CONTROL_MODE", "assistant")
    tts.clear_stop()
    jarvis_features.TIMERS.cancel()
    jarvis.PENDING.update(
        action=None, tool=None, arg_hash=None, description=None, args={}, expires=0.0, wake_heard=False
    )
    jarvis.HISTORY.clear()
    yield
    jarvis_features.TIMERS.cancel()
    tts.clear_stop()


def test_tts_stop_speaking_cancels_queued_clips():
    tts.stop_speaking()
    assert tts.is_stopped() is True
    c = tts.Clip("Hello world")
    c.engine = "edge-tts"
    c._done.set()
    assert tts.play_clip(c) == "stopped"

    with patch.object(jarvis.tts, "stop_speaking") as stop_fn:
        reply = jarvis.handle_command("stop speaking", wake_heard=True)
    assert reply == "Stopped."
    stop_fn.assert_called_once()


def test_timer_duration_parsing_schedule_list_and_cancel():
    assert jarvis_features.parse_duration_seconds("5 minutes") == 300
    assert jarvis_features.parse_duration_seconds("1 hour 10 mins 5 seconds") == 4205
    assert jarvis_features.parse_duration_seconds("forever") is None

    r1 = jarvis.handle_command("set a timer for 10 minutes tea break", wake_heard=True)
    assert "timer set for 10 minutes" in r1.lower()

    r_list = jarvis.handle_command("list timers", wake_heard=True)
    assert "tea break" in r_list.lower()

    r_cancel = jarvis.handle_command("cancel tea timer", wake_heard=True)
    assert "cancelled 1 timer" in r_cancel.lower()


def test_screen_vision_blocks_password_windows_and_analyzes_safe_windows(monkeypatch):
    monkeypatch.setattr(jarvis_features, "_active_window_title", lambda: "Bitwarden Password Manager")
    res_blocked = tools.execute_tool("analyze_screen", {"question": "What does this say?"})
    assert "error" in res_blocked
    assert "security" in res_blocked["error"].lower()

    monkeypatch.setattr(jarvis_features, "_active_window_title", lambda: "main.py - Visual Studio Code")
    fake_img = MagicMock()
    fake_img.width = 800
    fake_img.save = lambda buf, format="PNG": buf.write(b"\x89PNG\r\n\x1a\nfakepng")
    fake_pil = types.SimpleNamespace(
        Image=types.SimpleNamespace(Resampling=types.SimpleNamespace(LANCZOS=1)),
        ImageGrab=types.SimpleNamespace(grab=lambda: fake_img),
    )
    monkeypatch.setitem(sys.modules, "PIL", fake_pil)
    monkeypatch.setitem(sys.modules, "PIL.Image", fake_pil.Image)
    monkeypatch.setitem(sys.modules, "PIL.ImageGrab", fake_pil.ImageGrab)

    with patch.object(brain, "ask_vision", return_value="Syntax error on line 4.") as vision_mock:
        reply = jarvis.handle_command("look at my screen and explain the error", wake_heard=True)
    assert "Syntax error on line 4." in reply
    vision_mock.assert_called_once()


def test_clipboard_assistant_blocks_secrets_and_summarizes_safe_text(monkeypatch):
    fake_clip = types.SimpleNamespace(paste=lambda: "GEMINI_API_KEY=AIzaSyDummyKey123456789012345678")
    monkeypatch.setitem(sys.modules, "pyperclip", fake_clip)
    res_secret = tools.execute_tool("clipboard_assistant", {"action": "summarize"})
    assert "error" in res_secret
    assert "secret" in res_secret["error"].lower() or "password" in res_secret["error"].lower()

    fake_clip_ok = types.SimpleNamespace(paste=lambda: "Alfred now runs fast voice turns and safe Chrome automation.")
    monkeypatch.setitem(sys.modules, "pyperclip", fake_clip_ok)
    with patch.object(brain, "ask", return_value="Alfred supports fast voice and safe Chrome tools."):
        reply = jarvis.handle_command("summarize my clipboard", wake_heard=True)
    assert "safe chrome tools" in reply.lower()


def test_chrome_tab_control_lists_tabs_and_closes_via_uia_mock(monkeypatch):
    monkeypatch.setattr(
        jarvis_features,
        "list_chrome_tabs",
        lambda: {"status": "ok", "tabs": ["GitHub", "YouTube", "[Protected Tab]"], "count": 3},
    )
    reply = jarvis.handle_command("list chrome tabs", wake_heard=True)
    assert "GitHub" in reply and "YouTube" in reply

    monkeypatch.setattr(
        jarvis_features,
        "close_chrome_tab_uia",
        lambda q: {"status": "closed_tab", "matched_query": q, "tab_title": "YouTube"},
    )
    confirm_msg = jarvis.handle_command("close youtube tab in chrome", wake_heard=True)
    assert "confirm" in confirm_msg.lower()
    closed_msg = jarvis.handle_command("yes", wake_heard=True)
    assert "closed youtube in chrome" in closed_msg.lower()


def test_routine_runs_safe_steps_only(monkeypatch):
    executed = []

    def fake_exec(name, args=None):
        if name == "run_routine":
            return tools.run_routine(**(args or {}))
        executed.append((name, args))
        return {"status": "ok"}

    monkeypatch.setattr(tools, "execute_tool", fake_exec)
    reply = jarvis.handle_command("start coding mode", wake_heard=True)
    assert "started coding mode" in reply.lower()
    assert ("open_app", {"app_name": "vscode"}) in executed
    assert ("open_app", {"app_name": "terminal"}) in executed


def test_hud_null_contract_hotkey_and_dismiss_queue():
    null_h = hud.NullHud()
    null_h.start()
    null_h.set_status("online", "hello", pending_confirm=True)
    assert null_h.poll_hotkey() is False
    assert null_h.poll_confirm() is None
    assert null_h.poll_dismiss() is False
    assert null_h.is_dismissed() is False
    null_h.stop()

    dismissed_cb = []
    stopped_cb = []
    real_h = hud.JarvisHud(
        on_stop_speaking=lambda: stopped_cb.append(True),
        on_dismiss=lambda: dismissed_cb.append(True),
    )
    real_h._hotkey_events.put(True)
    real_h._confirm_events.put("yes")
    assert real_h.poll_hotkey() is True
    assert real_h.poll_hotkey() is False
    assert real_h.poll_confirm() == "yes"

    real_h.dismiss()
    assert real_h.is_dismissed() is True
    assert real_h.poll_dismiss() is True
    assert real_h.poll_dismiss() is False
    assert stopped_cb == [True]
    assert dismissed_cb == [True]


def test_hud_chat_input_streaming_and_mute_queues():
    null_h = hud.NullHud()
    null_h.begin_stream()
    null_h.stream_token("hi")
    null_h.end_stream("hi")
    null_h.append_chat("user", "hello")
    assert null_h.poll_input() is None
    assert null_h.poll_ui_command() is None
    assert null_h.is_voice_muted() is False

    h = hud.JarvisHud(initial_muted=False, start_expanded=False)
    h._input_events.put("Analyze https://stripe.com")
    h._ui_cmd_events.put("copy")
    assert h.poll_input() == "Analyze https://stripe.com"
    assert h.poll_input() is None
    assert h.poll_ui_command() == "copy"
    assert h.poll_ui_command() is None

    h.set_voice_muted(True)
    assert h.is_voice_muted() is True
    h.set_voice_muted(False)
    assert h.is_voice_muted() is False
    h.append_chat("assistant", "Full answer shown cleanly.")
    h.begin_stream()
    h.stream_token("Part 1 ")
    h.end_stream("Part 1")
    queued = []
    while not h._ui_queue.empty():
        queued.append(h._ui_queue.get_nowait()[0])
    assert "append_chat" in queued
    assert "begin_stream" in queued
    assert "stream_token" in queued
    assert "end_stream" in queued
