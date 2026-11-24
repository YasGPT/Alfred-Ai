"""Web actions fire only on an explicit request, never from a normal question.

The Chrome-tab bug: "google" and "search" were plain substring tests, so
questions that merely mentioned them opened a browser tab (command_log.jsonl,
16:12). Every case below is taken from that log or is the same shape.
"""

import json
from unittest.mock import patch

import pytest

import jarvis


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(jarvis, "LOG_FILE", str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(jarvis, "MEMORY_FILE", str(tmp_path / "mem.json"))
    jarvis.PENDING.update(action=None, expires=0.0, wake_heard=False)
    jarvis.LAST_MATCH.update(rule=None, url=None)
    yield
    jarvis.PENDING.update(action=None, expires=0.0, wake_heard=False)


@pytest.fixture
def browser():
    with patch.object(jarvis.webbrowser, "open") as opener, \
         patch.object(jarvis.requests, "get", side_effect=Exception("offline")):
        yield opener


# ---------- questions must never touch the browser ----------

@pytest.mark.parametrize("question", [
    # Logged for real at 16:12, each of these opened a Chrome tab.
    "ok google what is my name is tell me what is my name",
    "how did you open the google chrome",
    "don't open any google chromecast i asked you a question just answer me in text",
    # Same failure shapes: the word appears, but nobody asked for the web.
    "what is google",
    "who owns google",
    "what's the best way to search for a job",
    "tell me about my research project",
    "research papers on sleep",
    "is my search history private",
    "why did the display on my laptop go black",
    "can you explain how search engines work",
    "go to sleep",
    "how do I open a bank account",
    "what does play on words mean",
    "open up about your day",
])
def test_normal_questions_do_not_open_any_tab(question, browser):
    reply = jarvis.handle_command(question, wake_heard=True)
    try:
        browser.assert_not_called()
    except AssertionError:
        raise AssertionError(f"opened {browser.call_args} for {question!r}")
    # Whatever it does, it is not a web action.
    assert jarvis.LAST_MATCH["rule"] not in {
        "open_google", "web_search", "open_website", "open_domain",
        "open_site_name", "youtube",
    }
    assert reply is None or "sir" not in reply.lower()


# ---------- an explicit request still works ----------

class TestExplicitRequests:
    def test_open_google(self, browser):
        reply = jarvis.handle_command("open google", wake_heard=True)
        browser.assert_called_once_with("https://www.google.com")
        assert "google" in reply.lower()

    def test_go_to_google(self, browser):
        jarvis.handle_command("go to google", wake_heard=True)
        browser.assert_called_once_with("https://www.google.com")

    def test_search_google_for(self, browser):
        reply = jarvis.handle_command("search google for coldplay tickets", wake_heard=True)
        url = browser.call_args[0][0]
        assert url.startswith("https://www.google.com/search?q=")
        assert "coldplay" in url and "tickets" in url
        assert "coldplay tickets" in reply.lower()

    def test_google_keyword(self, browser):
        jarvis.handle_command("google weather in chennai", wake_heard=True)
        url = browser.call_args[0][0]
        assert "weather+in+chennai" in url or "weather%20in%20chennai" in url

    def test_search_for(self, browser):
        jarvis.handle_command("search for pizza places", wake_heard=True)
        assert "pizza" in browser.call_args[0][0]

    def test_open_the_website(self, browser):
        jarvis.handle_command("open the website github", wake_heard=True)
        browser.assert_called_once_with("https://github.com")

    def test_open_domain(self, browser):
        jarvis.handle_command("open youtube.com", wake_heard=True)
        browser.assert_called_once_with("https://youtube.com")

    def test_open_single_site_name(self, browser):
        jarvis.handle_command("open youtube", wake_heard=True)
        browser.assert_called_once_with("https://youtube.com")

    def test_play_on_youtube(self, browser):
        reply = jarvis.handle_command("play lofi beats on youtube", wake_heard=True)
        url = browser.call_args[0][0]
        assert url.startswith("https://www.youtube.com/results?search_query=")
        assert "lofi" in url
        assert "youtube" in reply.lower()

    def test_wake_phrase_and_please_are_ignored(self, browser):
        jarvis.handle_command("please search google for cat videos", wake_heard=True)
        assert "cat+videos" in browser.call_args[0][0] or "cat%20videos" in browser.call_args[0][0]


# ---------- the log names the rule that matched ----------

def _last_entry():
    with open(jarvis.LOG_FILE, encoding="utf-8") as f:
        lines = [json.loads(line) for line in f if line.strip()]
    return lines[-1]


def test_log_records_rule_and_url_for_a_search():
    with patch.object(jarvis.webbrowser, "open"), \
         patch.object(jarvis.tts, "speak"):
        jarvis.answer_utterance("search google for thinkpads", wake_heard=True)
    entry = _last_entry()
    assert entry["action"] == "command"
    assert entry["rule"] == "web_search"
    assert "thinkpads" in entry["url"]
    assert entry["heard"] == "search google for thinkpads"


def test_log_has_no_url_for_a_non_web_command():
    with patch.object(jarvis.tts, "speak"):
        jarvis.answer_utterance("what time is it", wake_heard=True)
    entry = _last_entry()
    assert entry["rule"] == "time"
    assert "url" not in entry


def test_logged_chrome_bug_would_have_named_the_rule():
    # Replaying the logged utterance: no browser, no web rule.
    with patch.object(jarvis.webbrowser, "open") as opener, \
         patch.object(jarvis.requests, "get", side_effect=Exception("offline")):
        assert jarvis.handle_command(
            "how did you open the google chrome", wake_heard=True
        ) is None
    opener.assert_not_called()
    assert jarvis.LAST_MATCH["rule"] is None
