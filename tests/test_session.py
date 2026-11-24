"""Session lifecycle: no premature ends, deadline refreshed after speaking.

Driven with a fake clock and a scripted `listen`, so no microphone is opened
and no audio is played.
"""

import json
import types

import pytest

import jarvis

OK = jarvis.ListenResult


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(jarvis, "MEMORY_FILE", str(tmp_path / "mem.json"))
    jarvis.PENDING.update(action=None, expires=0.0, wake_heard=False)
    jarvis.HISTORY.clear()
    yield


class Clock:
    def __init__(self, start=0.0):
        self.now = start

    def time(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def _use_clock(monkeypatch, clock):
    monkeypatch.setattr(jarvis, "time", types.SimpleNamespace(time=clock.time))


def _script(monkeypatch, clock, steps):
    """Patch jarvis.listen: each step is (ListenResult, seconds_elapsed)."""
    calls = []
    queue = list(steps)

    def fake_listen(recognizer, source, always_on, timeout=8, phrase_limit=None):
        calls.append({"t": clock.now, "timeout": timeout,
                      "phrase_limit": phrase_limit})
        if not queue:
            raise AssertionError("session listened more times than scripted")
        result, elapsed = queue.pop(0)
        clock.advance(elapsed)
        return result

    monkeypatch.setattr(jarvis, "listen", fake_listen)
    return calls


def _actions():
    with open(jarvis.LOG_FILE, encoding="utf-8") as f:
        return [json.loads(line)["action"] for line in f if line.strip()]


@pytest.fixture
def heard(monkeypatch):
    """Replace speaking and utterance handling; record what was handled."""
    handled = []
    monkeypatch.setattr(jarvis, "speak", lambda text: None)
    monkeypatch.setattr(jarvis, "_session_utterance",
                        lambda r, s, text: handled.append(text))
    return handled


# ---------- a misheard utterance never ends the session ----------

def test_not_understood_does_not_end_session(monkeypatch, heard):
    clock = Clock()
    _use_clock(monkeypatch, clock)
    _script(monkeypatch, clock, [
        (OK(None, "not_understood"), 2.0),      # garbled
        (OK("what time is it", "heard"), 1.0),  # next attempt works
        (OK(None, "timeout_no_speech"), 30.0),  # silence past the deadline
    ])
    reason = jarvis.active_session(None, None, timeout=10)
    assert heard == ["what time is it"]
    assert reason == "idle_timeout"


def test_repeated_garbles_only_end_on_idle_timeout(monkeypatch, heard):
    clock = Clock()
    _use_clock(monkeypatch, clock)
    steps = [(OK(None, "not_understood"), 1.0) for _ in range(5)]
    steps.append((OK(None, "timeout_no_speech"), 40.0))
    calls = _script(monkeypatch, clock, steps)
    reason = jarvis.active_session(None, None, timeout=10)
    assert len(calls) == 6          # kept listening through every garble
    assert heard == []              # nothing was acted on
    assert reason == "idle_timeout"


# ---------- the timer starts after Alfred finishes speaking ----------

def test_long_reply_does_not_eat_the_window(monkeypatch, heard):
    clock = Clock()
    _use_clock(monkeypatch, clock)
    calls = _script(monkeypatch, clock, [
        (OK("first question", "heard"), 1.0),
        (OK("second question", "heard"), 1.0),
        (OK(None, "timeout_no_speech"), 40.0),
    ])

    def slow_reply(recognizer, source, text):
        heard.append(text)
        clock.advance(9.0)          # Alfred speaks for nine seconds

    monkeypatch.setattr(jarvis, "_session_utterance", slow_reply)
    jarvis.active_session(None, None, timeout=10)
    assert heard == ["first question", "second question"]
    # The second listen began after the reply ended (t=9 -> 10), not at t=1.
    assert calls[1]["t"] == 10.0


# ---------- start/end are logged with the reason ----------

def test_session_start_and_end_logged_with_reason(monkeypatch, heard):
    clock = Clock()
    _use_clock(monkeypatch, clock)
    _script(monkeypatch, clock, [(OK(None, "timeout_no_speech"), 60.0)])
    jarvis.active_session(None, None, timeout=10)
    actions = _actions()
    assert "session:start:wake_phrase" in actions
    assert "session:end:idle_timeout" in actions


def test_interrupt_logged_as_interrupted(monkeypatch, heard):
    clock = Clock()
    _use_clock(monkeypatch, clock)

    def boom(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(jarvis, "listen", boom)
    with pytest.raises(KeyboardInterrupt):
        jarvis.active_session(None, None, timeout=10)
    assert "session:end:interrupted" in _actions()


def test_goodbye_logged_as_exit(monkeypatch, heard):
    clock = Clock()
    _use_clock(monkeypatch, clock)
    _script(monkeypatch, clock, [(OK("goodbye", "heard"), 1.0)])

    def exit_now(recognizer, source, text):
        raise SystemExit(0)

    monkeypatch.setattr(jarvis, "_session_utterance", exit_now)
    with pytest.raises(SystemExit):
        jarvis.active_session(None, None, timeout=10)
    assert "session:end:exit" in _actions()


# ---------- wake phrase re-arms; listen never overruns the deadline ----------

def test_wake_phrase_inside_session_rearms_without_handling(monkeypatch, heard):
    clock = Clock()
    _use_clock(monkeypatch, clock)
    _script(monkeypatch, clock, [
        (OK("hey alfred", "heard"), 1.0),
        (OK("open notepad", "heard"), 1.0),
        (OK(None, "timeout_no_speech"), 40.0),
    ])
    jarvis.active_session(None, None, timeout=10)
    assert heard == ["open notepad"]


def test_listen_timeout_never_exceeds_remaining_time(monkeypatch, heard):
    clock = Clock()
    _use_clock(monkeypatch, clock)
    calls = _script(monkeypatch, clock, [
        (OK(None, "timeout_no_speech"), 9.5),   # half a second left of a 10s window
        (OK(None, "timeout_no_speech"), 5.0),   # now past the deadline
    ])
    jarvis.active_session(None, None, timeout=10)
    assert calls[0]["timeout"] == pytest.approx(10.0)  # capped by the window
    assert calls[1]["timeout"] == pytest.approx(2.0)   # floored, not a 15s overrun
    assert len(calls) == 2


def test_in_session_phrase_limit_comes_from_config(monkeypatch, heard):
    clock = Clock()
    _use_clock(monkeypatch, clock)
    calls = _script(monkeypatch, clock, [(OK(None, "timeout_no_speech"), 60.0)])
    jarvis.active_session(None, None, timeout=10)
    assert calls[0]["phrase_limit"] == jarvis.config.SESSION_PHRASE_TIME_LIMIT
