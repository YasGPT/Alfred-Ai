"""Tests for Brandon's command matcher and confirmation gate.

SAFETY: subprocess is mocked everywhere — no real system commands ever run.
"""

import time
from unittest.mock import MagicMock, patch

import pytest

import jarvis


@pytest.fixture(autouse=True)
def reset_state():
    jarvis.PENDING.update(action=None, expires=0.0, wake_heard=False)
    jarvis.HISTORY.clear()
    yield
    jarvis.PENDING.update(action=None, expires=0.0, wake_heard=False)
    jarvis.HISTORY.clear()


# ---------- command matcher ----------

class TestCommands:
    def test_time(self):
        reply = jarvis.handle_command("what time is it")
        assert reply and "time is" in reply.lower()

    def test_date(self):
        reply = jarvis.handle_command("what day is it")
        assert reply and "today is" in reply.lower()

    def test_open_app_mocked(self):
        with patch.object(jarvis.subprocess, "Popen") as popen:
            reply = jarvis.handle_command("open notepad")
        assert "notepad" in reply.lower()
        popen.assert_called_once()

    def test_wake_phrase_stripped_before_matching(self):
        # Callers strip via wake.detect_wake; verify the remainder hits commands.
        import wake
        matched, rem = wake.detect_wake("hey alfred what time is it")
        assert matched and "time" in rem
        reply = jarvis.handle_command(rem)
        assert reply and "time is" in reply.lower()

    def test_bare_name_is_not_a_command(self):
        # "alfie" alone is not a built-in command — falls through to AI.
        assert jarvis.handle_command("alfie") is None

    def test_joke_fallback_offline(self):
        with patch.object(jarvis.requests, "get", side_effect=Exception("offline")):
            reply = jarvis.handle_command("tell me a joke")
        assert "avengers" in reply.lower()

    def test_memory_roundtrip(self, tmp_path, monkeypatch):
        monkeypatch.setattr(jarvis, "MEMORY_FILE", str(tmp_path / "mem.json"))
        jarvis.handle_command("remember that I like green tea")
        reply = jarvis.handle_command("what do you remember")
        assert "green tea" in reply.lower()

    def test_goodbye_returns_exit_sentinel(self):
        assert jarvis.handle_command("goodbye") == "__EXIT__"

    def test_unknown_returns_none_for_ai(self):
        assert jarvis.handle_command("quantum flux capacitor") is None


    def test_battery_mocked(self):
        mock_batt = MagicMock(percent=88, power_plugged=False)
        with patch("psutil.sensors_battery", return_value=mock_batt):
            reply = jarvis.handle_command("what is my battery")
        assert "88 percent" in reply

    def test_battery_mocked_charging(self):
        mock_batt = MagicMock(percent=95, power_plugged=True)
        with patch("psutil.sensors_battery", return_value=mock_batt):
            reply = jarvis.handle_command("battery status")
        assert "95 percent and charging" in reply


# ---------- destructive commands are DISABLED ----------


class TestDestructiveDisabled:
    @pytest.mark.parametrize("phrase", [
        "shutdown the computer",
        "shut down",
        "power off",
        "restart",
        "reboot",
        "lock the computer",
        "abort shutdown",
    ])
    def test_no_real_execution(self, phrase):
        with patch.object(jarvis.subprocess, "Popen") as popen:
            reply = jarvis.handle_command(phrase, wake_heard=True)
        assert "disabled" in reply.lower()
        popen.assert_not_called()

    def test_destructive_disabled_even_with_wake(self):
        with patch.object(jarvis.subprocess, "Popen") as popen:
            reply = jarvis.handle_command("shutdown", wake_heard=True)
        assert "disabled" in reply.lower()
        popen.assert_not_called()


# ---------- confirmation gate (for when destructive is re-enabled) ----------

class TestConfirmationGate:
    def _arm(self, wake_heard=True):
        return jarvis._request_confirm("shutdown", "power down", wake_heard=wake_heard)

    def test_requires_wake_word(self):
        reply = self._arm(wake_heard=False)
        assert "wake phrase" in reply.lower()
        assert jarvis.PENDING["action"] is None

    def test_arms_with_wake_word(self):
        reply = self._arm(wake_heard=True)
        assert "confirm" in reply.lower()
        assert jarvis.PENDING["action"] == "shutdown"
        assert jarvis.PENDING["arg_hash"] is not None
        # 15-second window per Hard Rule 4
        assert 14.0 <= jarvis.PENDING["expires"] - time.time() <= 15.5

    def test_confirm_within_window_executes_mocked(self):
        self._arm(wake_heard=True)
        with patch.object(jarvis.subprocess, "Popen") as popen:
            reply = jarvis.handle_command("confirm", wake_heard=True)
        assert "shutdown" in reply.lower()
        popen.assert_called_once()
        assert "shutdown" in popen.call_args[0][0]
        # Verified shell=False is strictly enforced
        assert popen.call_args[1].get("shell") is False

    def test_yes_confirms_within_window(self):
        self._arm(wake_heard=True)
        with patch.object(jarvis.subprocess, "Popen") as popen:
            reply = jarvis.handle_command("yes", wake_heard=True)
        assert "shutdown" in reply.lower()
        popen.assert_called_once()

    def test_expired_confirmation_ignored(self):
        self._arm(wake_heard=True)
        jarvis.PENDING["expires"] = time.time() - 1  # force expiry
        reply = jarvis.handle_command("confirm", wake_heard=True)
        assert jarvis.PENDING["action"] is None
        # Expired request is dropped; stray "confirm" falls through to the AI.
        assert reply is None

    def test_cancel_clears_pending(self):
        self._arm(wake_heard=True)
        reply = jarvis.handle_command("cancel", wake_heard=True)
        assert "cancel" in reply.lower()
        assert jarvis.PENDING["action"] is None

    def test_stop_clears_pending(self):
        self._arm(wake_heard=True)
        reply = jarvis.handle_command("stop", wake_heard=True)
        assert "cancel" in reply.lower()
        assert jarvis.PENDING["action"] is None

    def test_anything_else_cancels_pending_per_hard_rule_4(self):
        self._arm(wake_heard=True)
        reply = jarvis.handle_command("what time is it", wake_heard=True)
        assert "cancel" in reply.lower()
        assert jarvis.PENDING["action"] is None

    def test_confirm_without_wake_in_session_ignored(self):
        # Even if somehow armed, confirmation requires wake_heard context.
        jarvis.PENDING.update(action="shutdown", expires=time.time() + 15, wake_heard=False)
        reply = jarvis.handle_command("confirm", wake_heard=True)
        assert "wake phrase" in reply.lower()
        assert jarvis.PENDING["action"] is None

