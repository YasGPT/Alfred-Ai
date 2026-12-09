import json
import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND.parent
for p in (str(BACKEND), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from app import db  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    db.init_db()
    return TestClient_factory(monkeypatch)


def TestClient_factory(monkeypatch):
    from fastapi.testclient import TestClient
    from app import config as app_config

    monkeypatch.setattr(app_config, "ALFRED_TOKEN", "")
    return TestClient(app)


def test_health(client):
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_auth_enforced_when_token_set(client, monkeypatch):
    from app import config as app_config

    monkeypatch.setattr(app_config, "ALFRED_TOKEN", "secret-123")
    assert client.get("/api/v1/health").status_code == 401
    assert client.get(
        "/api/v1/health",
        headers={"Authorization": "Bearer secret-123"},
    ).status_code == 200


def test_chat_validation(client):
    assert client.post("/api/v1/chat", json={}).status_code == 422
    assert client.post("/api/v1/chat",
                       json={"message": ""}).status_code == 422
    assert client.post(
        "/api/v1/chat",
        json={"message": "x" * 5000}).status_code == 422


def test_chat_success(client, monkeypatch):
    monkeypatch.setattr(
        "app.main.brain.ask",
        lambda prompt, history=None, **kw: "Hi there!")
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test-brain")
    r = client.post("/api/v1/chat", json={"message": "hello alfred"})
    assert r.status_code == 200
    body = r.json()
    assert body["reply"] == "Hi there!"
    assert body["session_id"]
    assert body["backend"] == "test-brain"
    assert body["action"] is None

    r2 = client.post("/api/v1/chat",
                     json={"message": "again", "session_id": body["session_id"]})
    assert r2.status_code == 200


def test_chat_session_continuity(client, monkeypatch):
    seen_histories = []

    def fake_ask(prompt, history=None, **kw):
        seen_histories.append(list(history or []))
        return f"echo:{prompt}"

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")
    sid = client.post("/api/v1/chat",
                      json={"message": "first"}).json()["session_id"]
    client.post("/api/v1/chat",
                json={"message": "second", "session_id": sid})
    assert seen_histories[-1] == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "echo:first"}]


def test_chat_uses_mobile_prompt_language_and_disables_tools(client, monkeypatch):
    captured = {}

    def fake_ask(prompt, history=None, *, system=None, max_tokens=None, enable_tools=True):
        captured["system"] = system
        captured["max_tokens"] = max_tokens
        captured["enable_tools"] = enable_tools
        return json.dumps({
            "reply": "வணக்கம்!\n- எப்படி இருக்கீங்க?",
            "pending_action": None,
            "action": None,
        })

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")
    r = client.post(
        "/api/v1/chat",
        json={
            "message": "vanakkam",
            "language": "ta",
            "client_context": {"installed_apps": ["spotify", "chrome"]},
        },
    )
    assert r.status_code == 200
    assert r.json()["reply"] == "வணக்கம்!\n- எப்படி இருக்கீங்க?"
    assert captured["enable_tools"] is False
    assert "Tamil" in captured["system"]
    assert "spotify (Spotify)" in captured["system"]


def test_multi_turn_music_clarification_workflow(client, monkeypatch):
    systems_seen = []

    def fake_ask(prompt, history=None, *, system=None, max_tokens=None, enable_tools=True):
        systems_seen.append(system)
        lower = prompt.lower()
        if "play a song" in lower:
            return json.dumps({
                "reply": "Sure! Which music app would you like me to use? Spotify, YouTube Music, or YouTube?",
                "pending_action": {"intent": "play_music", "slots": {}, "missing": ["app", "song"]},
                "action": None,
            })
        if lower.strip() == "spotify":
            assert '"intent": "play_music"' in system
            return json.dumps({
                "reply": "What song would you like to hear?",
                "pending_action": {"intent": "play_music", "slots": {"app": "spotify"}, "missing": ["song"]},
                "action": None,
            })
        assert '"app": "spotify"' in system
        return json.dumps({
            "reply": "Opening Spotify to play Perfect by Ed Sheeran.",
            "pending_action": None,
            "action": {
                "type": "play_music",
                "app": "spotify",
                "song": "Perfect",
                "artist": "Ed Sheeran",
            },
        })

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")
    ctx = {"installed_apps": ["spotify", "youtube_music", "youtube"]}

    r1 = client.post("/api/v1/chat", json={"message": "Play a song", "client_context": ctx})
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["action"] is None
    assert b1["pending_action"]["intent"] == "play_music"
    sid = b1["session_id"]

    r2 = client.post("/api/v1/chat", json={"message": "Spotify", "session_id": sid, "client_context": ctx})
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["action"] is None
    assert b2["pending_action"]["slots"]["app"] == "spotify"

    r3 = client.post("/api/v1/chat", json={"message": "Play Perfect by Ed Sheeran", "session_id": sid, "client_context": ctx})
    assert r3.status_code == 200
    b3 = r3.json()
    assert b3["pending_action"] is None
    assert b3["action"] == {
        "type": "play_music",
        "app": "spotify",
        "song": "Perfect",
        "artist": "Ed Sheeran",
    }
    # Pending action cleared in DB for subsequent turns
    assert db.get_pending_action(sid) is None


def test_uninstalled_music_app_is_caught_and_asks_alternative(client, monkeypatch):
    def fake_ask(prompt, history=None, **kw):
        return json.dumps({
            "reply": "Playing on Spotify.",
            "pending_action": None,
            "action": {"type": "play_music", "app": "spotify", "song": "Perfect"},
        })

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")

    r = client.post(
        "/api/v1/chat",
        json={
            "message": "Play Perfect on Spotify",
            "client_context": {"installed_apps": ["youtube_music", "chrome"]},
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["action"] is None
    assert "Spotify doesn't seem to be installed" in body["reply"]
    assert "YouTube Music" in body["reply"]
    assert body["pending_action"]["slots"]["song"] == "Perfect"


def test_unknown_or_shell_action_from_llm_is_rejected(client, monkeypatch):
    def fake_ask(prompt, history=None, **kw):
        return json.dumps({
            "reply": "Running command now.",
            "pending_action": None,
            "action": {"type": "shell", "cmd": "rm -rf /"},
        })

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")

    r = client.post("/api/v1/chat", json={"message": "delete everything"})
    assert r.status_code == 200
    assert r.json()["action"] is None


def test_dial_phone_enforces_confirmation(client, monkeypatch):
    def fake_ask(prompt, history=None, **kw):
        return json.dumps({
            "reply": "Should I open your dialer to call Mom?",
            "pending_action": None,
            "action": {"type": "dial_phone", "contact_name": "Mom"},
        })

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")

    r = client.post("/api/v1/chat", json={"message": "Call Mom"})
    assert r.status_code == 200
    assert r.json()["action"] == {
        "type": "dial_phone",
        "contact_name": "Mom",
        "requires_confirmation": True,
    }


def test_chat_backend_failure(client, monkeypatch):
    def boom(prompt, history=None, **kw):
        raise RuntimeError("provider down")

    monkeypatch.setattr("app.main.brain.ask", boom)
    r = client.post("/api/v1/chat", json={"message": "hi"})
    assert r.status_code == 502


def test_chat_stream(client, monkeypatch):
    def fake_stream(prompt, history=None, **kw):
        yield "Hello "
        yield "world"

    monkeypatch.setattr("app.main.brain.ask_stream", fake_stream)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")
    with client.stream("POST", "/api/v1/chat/stream",
                       json={"message": "hi"}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        body = "".join(r.iter_text())
    assert '"text": "Hello "' in body or '"text":"Hello "' in body
    assert '"type": "done"' in body or '"type":"done"' in body


def test_chat_stream_json_envelope_streams_clean_reply(client, monkeypatch):
    def fake_stream(prompt, history=None, **kw):
        yield '{"reply": "Sure, '
        yield 'opening YouTube Music.", '
        yield '"pending_action": null, "action": {"type": "open_app", "app": "youtube_music"}}'

    monkeypatch.setattr("app.main.brain.ask_stream", fake_stream)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")
    with client.stream(
        "POST",
        "/api/v1/chat/stream",
        json={"message": "open youtube music", "client_context": {"installed_apps": ["youtube_music"]}},
    ) as r:
        assert r.status_code == 200
        body = "".join(r.iter_text())
    assert '"text": "Sure, "' in body or '"text":"Sure, "' in body
    assert '"text": "opening YouTube Music."' in body or '"text":"opening YouTube Music."' in body
    assert '"type": "action"' in body or '"type":"action"' in body
    assert "youtube_music" in body


def test_memory_crud(client):
    r = client.post("/api/v1/memory",
                    json={"fact": "Likes chai", "category": "prefs"})
    assert r.status_code == 201
    mid = r.json()["id"]

    r = client.get("/api/v1/memory")
    assert any(m["fact_text"] == "Likes chai" for m in r.json()["memories"])

    assert client.delete(f"/api/v1/memory/{mid}").status_code == 200
    assert client.delete(f"/api/v1/memory/{mid}").status_code == 404


def test_clear_chat(client, monkeypatch):
    monkeypatch.setattr("app.main.brain.ask", lambda p, h=None, **kw: "ok")
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "t")
    sid = client.post("/api/v1/chat", json={"message": "hi"}).json()["session_id"]
    db.set_pending_action(sid, {"intent": "play_music", "slots": {}, "missing": ["song"]})
    r = client.delete(f"/api/v1/chat/{sid}")
    assert r.json()["cleared"] >= 2
    assert db.get_pending_action(sid) is None


def test_chat_forwards_mobile_temperature_and_models(client, monkeypatch):
    captured = {}

    def fake_ask(
        prompt,
        history=None,
        system=None,
        max_tokens=None,
        enable_tools=None,
        models=None,
        temperature=None,
    ):
        captured["system"] = system
        captured["max_tokens"] = max_tokens
        captured["enable_tools"] = enable_tools
        captured["models"] = models
        captured["temperature"] = temperature
        return json.dumps({"reply": "Accurate answer.", "pending_action": None, "action": None})

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "gemini")

    r = client.post("/api/v1/chat", json={"message": "What is 2+2?"})
    assert r.status_code == 200
    assert captured["temperature"] == 0.3
    assert captured["enable_tools"] is False
    assert isinstance(captured["models"], (list, tuple)) and len(captured["models"]) >= 1
    assert captured["max_tokens"] >= 1024


def test_tts_endpoint(client, monkeypatch):
    import base64
    import types

    calls = []

    class FakeCommunicate:
        def __init__(self, text, voice):
            calls.append((text, voice))

        async def stream(self):
            yield {"type": "audio", "data": b"ID3"}
            yield {"type": "WordBoundary"}
            yield {"type": "audio", "data": b"MP3DATA"}

    fake_mod = types.SimpleNamespace(Communicate=FakeCommunicate)
    monkeypatch.setitem(sys.modules, "edge_tts", fake_mod)

    r_en = client.post("/api/v1/tts", json={"text": "**Hello** [Alfred](https://x.y)!", "language": "en"})
    assert r_en.status_code == 200
    body_en = r_en.json()
    assert body_en["voice"] == "en-GB-RyanNeural"
    assert body_en["mime"] == "audio/mpeg"
    assert base64.b64decode(body_en["audio_base64"]) == b"ID3MP3DATA"
    assert calls[-1] == ("Hello Alfred!", "en-GB-RyanNeural")

    r_ta = client.post("/api/v1/tts", json={"text": "Vanakkam", "language": "ta-IN"})
    assert r_ta.status_code == 200
    assert r_ta.json()["voice"] == "ta-IN-ValluvarNeural"

    r_hi = client.post("/api/v1/tts", json={"text": "Namaste", "language": "hi"})
    assert r_hi.status_code == 200
    assert r_hi.json()["voice"] == "hi-IN-MadhurNeural"


def test_tts_validation(client, monkeypatch):
    import types

    class FailingCommunicate:
        def __init__(self, text, voice):
            pass

        async def stream(self):
            raise RuntimeError("network error")
            yield  # pragma: no cover

    assert client.post("/api/v1/tts", json={"text": ""}).status_code == 422
    assert client.post("/api/v1/tts", json={"text": "### ***"}).status_code == 422

    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=FailingCommunicate))
    assert client.post("/api/v1/tts", json={"text": "Hello"}).status_code == 502


def test_action_registry_isolation_and_clarification_slot_merge(client, monkeypatch):
    from app import actions, config as app_config, main as app_main

    # Mobile backend never imports desktop tool modules or enables desktop tools
    assert app_config.TOOLS_ENABLED is False
    assert not any(hasattr(mod, bad) for mod in (actions, app_main) for bad in ("jarvis", "desktop_control", "tools"))
    reg = actions.list_registered_actions()
    assert set(reg.keys()) == {
        "play_music", "open_app", "open_settings", "open_url",
        "dial_phone", "set_timer", "set_reminder",
    }
    assert reg["dial_phone"]["requires_confirmation"] is True
    assert "android.permission.READ_CONTACTS" in reg["dial_phone"]["required_permissions"]

    # Health endpoint reports non-secret provider & tools_enabled=False cleanly
    h = client.get("/api/v1/health").json()
    assert h["status"] == "ok"
    assert h["tools_enabled"] is False

    # Turn 1 sets pending music app='spotify', missing='song'
    # Turn 2 simulates LLM outputting incomplete action {"type":"play_music","song":"Believer"} missing app:
    # backend clarification state machine merges saved slot app='spotify' deterministically.
    calls = {"n": 0}

    def fake_ask(prompt, history=None, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return json.dumps({
                "reply": "What song would you like on Spotify?",
                "pending_action": {"intent": "play_music", "slots": {"app": "spotify"}, "missing": ["song"]},
                "action": None,
            })
        return json.dumps({
            "reply": "Playing Believer on Spotify.",
            "pending_action": None,
            "action": {"type": "play_music", "song": "Believer"},
        })

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")
    ctx = {"installed_apps": ["spotify", "youtube_music"]}
    r1 = client.post("/api/v1/chat", json={"message": "play on spotify", "client_context": ctx})
    assert r1.json()["action"] is None
    assert r1.json()["pending_action"]["slots"] == {"app": "spotify"}

    r2 = client.post("/api/v1/chat", json={
        "message": "Believer",
        "session_id": r1.json()["session_id"],
        "client_context": ctx,
    })
    assert r2.status_code == 200
    assert r2.json()["action"] == {"type": "play_music", "app": "spotify", "song": "Believer"}
    assert r2.json()["pending_action"] is None


def test_mobile_provider_override_forwards_primary_safely(client, monkeypatch):
    from app import config as app_config

    seen = {}

    def fake_ask(prompt, history=None, *, system=None, max_tokens=None, enable_tools=True, models=None, temperature=None, primary=None):
        seen["primary"] = primary
        seen["enable_tools"] = enable_tools
        return "Hello from configured provider"

    monkeypatch.setattr(app_config, "MOBILE_BRAIN_PRIMARY", "groq")
    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "Groq (test)")

    r = client.post("/api/v1/chat", json={"message": "hi"})
    assert r.status_code == 200
    assert seen == {"primary": "groq", "enable_tools": False}


def test_tanglish_detection_followup_context_and_chat_history_persistence(client, monkeypatch):
    seen_prompts = []

    def fake_ask(prompt, history=None, *, system=None, max_tokens=None, enable_tools=True, models=None, temperature=None):
        seen_prompts.append((prompt, list(history or []), system))
        if "CEO" in prompt:
            return json.dumps({"reply": "Sundar Pichai leads Google.", "pending_action": None, "action": None})
        if "old is he" in prompt.lower():
            assert any("Sundar Pichai" in m["content"] for m in (history or []))
            return json.dumps({"reply": "Sundar Pichai was born in 1972.", "pending_action": None, "action": None})
        assert "Tanglish" in system
        return json.dumps({"reply": "Sure machan, REST API simple-a explain panren!", "pending_action": None, "action": None})

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")

    r1 = client.post("/api/v1/chat", json={"message": "Who is the CEO of Google?"})
    sid = r1.json()["session_id"]
    r2 = client.post("/api/v1/chat", json={"message": "How old is he?", "session_id": sid})
    assert "1972" in r2.json()["reply"]

    r3 = client.post("/api/v1/chat", json={"message": "machan REST API explain pannu", "session_id": sid})
    assert "REST API" in r3.json()["reply"]

    hist_resp = client.get(f"/api/v1/chat/{sid}")
    assert hist_resp.status_code == 200
    msgs = hist_resp.json()["messages"]
    assert len(msgs) == 6
    assert msgs[0]["content"] == "Who is the CEO of Google?"
    assert msgs[3]["content"] == "Sundar Pichai was born in 1972."


def test_multi_step_timer_reminder_ambiguous_ampm_and_topic_switch(client, monkeypatch):
    def fake_ask(prompt, history=None, **kw):
        low = prompt.lower()
        if low == "set a timer":
            return json.dumps({
                "reply": "For how long should I set the timer?",
                "pending_action": {"intent": "set_timer", "slots": {}, "missing": ["duration_seconds"]},
                "action": None,
            })
        if low == "10 minutes":
            return json.dumps({"reply": "Opening Clock for a 10 minute timer.", "pending_action": None, "action": None})
        if "study java at 8" in low:
            return json.dumps({
                "reply": "Got it — study Java. Did you mean 8:00 AM or 8:00 PM?",
                "pending_action": None,
                "action": {"type": "set_reminder", "title": "Study Java", "time_24h": "08:00"},
            })
        if low == "8 pm":
            return json.dumps({"reply": "Opening reminder for Study Java at 8:00 PM.", "pending_action": None, "action": None})
        return json.dumps({"reply": "How about learning a quick Python trick?", "pending_action": None, "action": None})

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")

    # 1) Multi-step timer
    t1 = client.post("/api/v1/chat", json={"message": "Set a timer"})
    sid = t1.json()["session_id"]
    assert t1.json()["action"] is None
    assert t1.json()["pending_action"]["intent"] == "set_timer"

    t2 = client.post("/api/v1/chat", json={"message": "10 minutes", "session_id": sid})
    assert t2.json()["action"] == {"type": "set_timer", "duration_seconds": 600}
    assert t2.json()["pending_action"] is None

    # 2) Multi-step reminder with ambiguous 'at 8' clarified to '8 PM'
    rem1 = client.post("/api/v1/chat", json={"message": "Remind me to study Java at 8", "session_id": sid})
    assert rem1.json()["action"] is None
    assert rem1.json()["pending_action"]["intent"] == "set_reminder"
    assert rem1.json()["pending_action"]["missing"] == ["ambiguous_ampm"]

    rem2 = client.post("/api/v1/chat", json={"message": "8 PM", "session_id": sid})
    assert rem2.json()["action"] == {
        "type": "set_reminder",
        "title": "Study Java",
        "time_24h": "20:00",
        "requires_confirmation": True,
    }
    assert db.get_pending_action(sid) is None

    # 3) Casual boredom while no action should NOT launch any app
    bored = client.post("/api/v1/chat", json={"message": "I am feeling bored. Do something interesting.", "session_id": sid})
    assert bored.json()["action"] is None


def test_memory_secret_rejection_dedup_conflict_and_patch(client):
    # Secrets/OTPs/keys rejected with 422
    assert client.post("/api/v1/memory", json={"fact": "my password is secret123"}).status_code == 422
    assert client.post("/api/v1/memory", json={"fact": "OTP is 458912"}).status_code == 422
    assert client.post("/api/v1/memory", json={"fact": "API key gsk_1234567890abcdef1234"}).status_code == 422

    # Conflict replaces previous single-slot fact cleanly
    r1 = client.post("/api/v1/memory", json={"fact": "my name is Alex", "category": "personal"})
    assert r1.status_code == 201
    mid = r1.json()["id"]

    r2 = client.post("/api/v1/memory", json={"fact": "my name is Yas", "category": "personal"})
    assert r2.status_code == 201
    assert r2.json()["id"] == mid

    mems = client.get("/api/v1/memory").json()["memories"]
    assert len(mems) == 1
    assert mems[0]["fact_text"] == "my name is Yas"

    # PATCH update works and still rejects secrets
    assert client.patch(f"/api/v1/memory/{mid}", json={"fact": "my password is x"}).status_code == 422
    upd = client.patch(f"/api/v1/memory/{mid}", json={"fact": "my name is Yasar"})
    assert upd.status_code == 200
    assert upd.json()["fact_text"] == "my name is Yasar"


def test_live_weather_note_injected_and_offline_honesty(client, monkeypatch):
    from app import web_info

    monkeypatch.setattr(
        web_info,
        "fetch_live_weather",
        lambda city, timeout=3.5: {"error": "Live weather lookup unavailable (ConnectionError)."},
    )
    captured = {}

    def fake_ask(prompt, history=None, *, system=None, **kw):
        captured["system"] = system
        return json.dumps({
            "reply": "Live weather lookup is unavailable right now.",
            "pending_action": None,
            "action": None,
        })

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")
    r = client.post("/api/v1/chat", json={"message": "What is the weather in Chennai?"})
    assert r.status_code == 200
    assert "LIVE WEATHER UNAVAILABLE" in captured["system"]


def test_real_all_providers_failed_returns_502_not_fake_ok(client, monkeypatch):
    import brain as root_brain

    monkeypatch.setattr(root_brain, "GEMINI_API_KEY", "")
    monkeypatch.setattr(root_brain, "GROQ_API_KEY", "")
    monkeypatch.setattr(root_brain, "OPENAI_API_KEY", "")
    monkeypatch.setattr(root_brain, "DASHSCOPE_API_KEY", "")
    monkeypatch.setattr(root_brain, "_check_ollama", lambda: False)

    r = client.post("/api/v1/chat", json={"message": "Explain microservices"})
    assert r.status_code == 502
    assert "unavailable" in r.json()["detail"].lower()


def test_sessions_lifecycle_search_rename_pin_and_delete(client, monkeypatch):
    monkeypatch.setattr(
        "app.main.brain.ask",
        lambda prompt, history=None, **kw: json.dumps({
            "reply": f"Answer: {prompt}",
            "pending_action": None,
            "action": None,
        }),
    )
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")

    r1 = client.post("/api/v1/chat", json={"message": "Explain Python asyncio event loop simply"})
    sid1 = r1.json()["session_id"]
    r2 = client.post("/api/v1/chat", json={"message": "Compare FastAPI and Django REST"})
    sid2 = r2.json()["session_id"]

    listing = client.get("/api/v1/sessions")
    assert listing.status_code == 200
    sessions = listing.json()["sessions"]
    assert {s["session_id"] for s in sessions} == {sid1, sid2}
    assert any("asyncio" in s["title"].lower() for s in sessions)

    filtered = client.get("/api/v1/sessions?q=Django")
    assert [s["session_id"] for s in filtered.json()["sessions"]] == [sid2]

    upd = client.patch(f"/api/v1/sessions/{sid1}", json={"title": "Async Deep Dive", "pinned": True})
    assert upd.status_code == 200
    assert upd.json()["title"] == "Async Deep Dive"
    assert upd.json()["pinned"] is True

    # Pinned session appears first
    re_list = client.get("/api/v1/sessions").json()["sessions"]
    assert re_list[0]["session_id"] == sid1

    deleted = client.delete(f"/api/v1/sessions/{sid1}")
    assert deleted.status_code == 200
    assert [s["session_id"] for s in client.get("/api/v1/sessions").json()["sessions"]] == [sid2]


def test_temporary_chat_and_regenerate_rewind(client, monkeypatch):
    calls = []

    def fake_ask(prompt, history=None, **kw):
        calls.append((prompt, list(history or [])))
        return json.dumps({
            "reply": f"v{len(calls)} for {prompt}",
            "pending_action": None,
            "action": None,
        })

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")

    # Temporary chat does not write SQLite sessions or messages
    temp_res = client.post(
        "/api/v1/chat",
        json={
            "message": "Keep this off record",
            "temporary": True,
            "client_history": [{"role": "user", "content": "prev"}, {"role": "assistant", "content": "ok"}],
        },
    )
    assert temp_res.status_code == 200
    assert client.get("/api/v1/sessions").json()["sessions"] == []
    assert calls[-1][1] == [{"role": "user", "content": "prev"}, {"role": "assistant", "content": "ok"}]

    # Regenerate rewinds previous turn cleanly without duplicate user rows
    first = client.post("/api/v1/chat", json={"message": "Explain Docker layers"})
    sid = first.json()["session_id"]
    regen = client.post(
        "/api/v1/chat",
        json={"message": "Explain Docker layers", "session_id": sid, "regenerate": True},
    )
    assert regen.status_code == 200
    assert regen.json()["reply"].startswith("v3")
    msgs = client.get(f"/api/v1/chat/{sid}").json()["messages"]
    assert len(msgs) == 2
    assert msgs[0]["content"] == "Explain Docker layers"
    assert msgs[1]["content"].startswith("v3")


def test_profile_custom_instructions_deep_mode_and_web_sources(client, monkeypatch):
    from app import web_info

    put_res = client.put(
        "/api/v1/profile",
        json={
            "about_user": "Final year CS student in Chennai",
            "response_style": "Use crisp bullet points",
        },
    )
    assert put_res.status_code == 200
    assert client.get("/api/v1/profile").json()["about_user"] == "Final year CS student in Chennai"

    monkeypatch.setattr(
        web_info,
        "search_web_sources",
        lambda q, max_results=4, timeout=4.0: [
            {
                "title": "Python Docs",
                "url": "https://docs.python.org/3/",
                "domain": "docs.python.org",
                "snippet": "Official Python documentation",
            }
        ],
    )

    seen_systems = []

    def fake_ask(prompt, history=None, *, system=None, max_tokens=None, **kw):
        seen_systems.append((system, max_tokens))
        return json.dumps({
            "thought_summary": "Checked custom instructions and web sources.",
            "reply": "Here is a crisp summary.",
            "pending_action": None,
            "action": None,
        })

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")

    res = client.post(
        "/api/v1/chat",
        json={
            "message": "Remember that I prefer concise Python examples",
            "mode": "deep",
            "web_search": "on",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert "Final year CS student in Chennai" in seen_systems[-1][0]
    assert "DEEP REASONING" in seen_systems[-1][0]
    assert seen_systems[-1][1] >= 4096
    assert body["thinking"] == "Checked custom instructions and web sources."
    assert body["thinking_seconds"] is not None
    assert body["sources"][0]["domain"] == "docs.python.org"
    assert body["memory_saved"] is not None
    assert "concise Python examples" in body["memory_saved"]["fact"]


def test_attachments_image_and_text_document_handling(client, monkeypatch):
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "gemini-vision")

    seen_text_prompts = []
    monkeypatch.setattr(
        "app.main.brain.ask",
        lambda prompt, history=None, **kw: (seen_text_prompts.append(prompt) or json.dumps({
            "reply": "Found 2 bugs in main.py",
            "pending_action": None,
            "action": None,
        })),
    )
    doc_res = client.post(
        "/api/v1/chat",
        json={
            "message": "Review this code",
            "attachments": [
                {
                    "kind": "document",
                    "name": "main.py",
                    "mime_type": "text/x-python",
                    "text_content": "print('hello')",
                }
            ],
        },
    )
    assert doc_res.status_code == 200
    assert "[Attached file: main.py" in seen_text_prompts[-1]

    # Binary image routes cleanly through multimodal helper
    monkeypatch.setattr(
        "app.main.multimodal.ask_with_attachments",
        lambda prompt, history, sys_prompt, parts, **kw: json.dumps({
            "reply": f"Saw {len(parts)} image ({parts[0]['mime_type']}).",
            "pending_action": None,
            "action": None,
        }),
    )
    img_res = client.post(
        "/api/v1/chat",
        json={
            "message": "What is in this screenshot?",
            "attachments": [
                {
                    "kind": "image",
                    "name": "shot.jpg",
                    "mime_type": "image/jpeg",
                    "data_base64": "AQID",
                }
            ],
        },
    )
    assert img_res.status_code == 200
    assert "image/jpeg" in img_res.json()["reply"]

    bad_res = client.post(
        "/api/v1/chat",
        json={
            "message": "Check this",
            "attachments": [
                {
                    "kind": "document",
                    "name": "bad.exe",
                    "mime_type": "application/x-msdownload",
                    "data_base64": "AQID",
                }
            ],
        },
    )
    assert bad_res.status_code == 422


def test_website_analysis_ssrf_safety_and_blueprint_prompt(client, monkeypatch):
    from app import actions, web_info
    import intelligence

    # SSRF validation must block loopback, private LAN IPs, credentials, and non-http schemes
    for bad_url in (
        "http://127.0.0.1:8000/api/v1/health",
        "http://192.168.1.8:8000",
        "http://localhost:3000",
        "https://user:pass@example.com",
        "file:///etc/passwd",
    ):
        ok, _clean, err = web_info._validate_public_url(bad_url)
        assert ok is False
        assert err

    # Pure "open URL" command stays browser-open action, while "analyze URL" triggers website inspection
    assert intelligence.classify_live_query("open https://example.com")[0] is None
    kind, target = intelligence.classify_live_query(
        "analyze https://studio-ref.com and give me full prompt to build it"
    )
    assert kind == "website"
    assert target == "https://studio-ref.com"

    # Mock fetch_website_analysis so network is not touched in unit tests
    monkeypatch.setattr(
        web_info,
        "fetch_website_analysis",
        lambda url, timeout=6.0: {
            "final_url": "https://studio-ref.com",
            "domain": "studio-ref.com",
            "title": "Studio Ref — Creative Web Agency",
            "description": "Design-forward sites built fast.",
            "theme_color": "#0a0a0a",
            "fonts": ["Inter", "Space Grotesk"],
            "colors": ["#0a0a0a", "#ffffff"],
            "tech_hints": ["Next.js", "Tailwind CSS"],
            "nav_items": ["Work", "Services", "Pricing", "Contact"],
            "ctas": ["Start a Project", "View Case Studies"],
            "forms": ["email: Enter your email"],
            "headings": ["H1: Digital Products Built Cleanly", "H2: Our Process", "H2: Transparent Pricing"],
            "body_excerpt": "We craft fast, accessible interfaces for SaaS teams.",
            "spa_js_rendered": False,
        },
    )

    seen = {}

    def fake_ask(prompt, history=None, *, system=None, max_tokens=None, **kw):
        seen["system"] = system
        seen["max_tokens"] = max_tokens
        return json.dumps({
            "reply": "Simple summary.\n\n```markdown\n{\"example\": true}\nFull build prompt here.\n```",
            "pending_action": None,
            "action": None,
        })

    monkeypatch.setattr("app.main.brain.ask", fake_ask)
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test")

    res = client.post(
        "/api/v1/chat",
        json={"message": "Analyze https://studio-ref.com and explain me with full prompt"},
    )
    assert res.status_code == 200
    body = res.json()
    assert "VERIFIED WEBSITE INSPECTION" in seen["system"]
    assert "WEBSITE ANALYSIS & BUILD-PROMPT WORKFLOW" in seen["system"]
    assert "Studio Ref — Creative Web Agency" in seen["system"]
    assert "Next.js, Tailwind CSS" in seen["system"]
    assert body["action"] is None
    assert body["sources"][0]["url"] == "https://studio-ref.com"
    assert "Full build prompt here." in body["reply"]

    # Ensure outer fence streaming extraction + inner code block parsing do not break
    is_json, streamed = actions.extract_reply_stream_text('```json\n{"reply": "Hello\\nWorld')
    assert is_json is True
    assert streamed == "Hello\nWorld"


def test_backend_deep_website_subpages_note_and_sources(client, monkeypatch):
    from app import web_info
    import website_analyzer

    def fake_page(url: str, timeout: float = 5.0):
        if url.endswith("/pricing"):
            return {
                "final_url": "https://multi-ref.com/pricing",
                "domain": "multi-ref.com",
                "title": "Pricing Plans — Multi Ref",
                "description": "Simple transparent tiers.",
                "headings": ["H1: Pricing Tiers"],
                "ctas": ["Choose Pro"],
                "nav_items": [],
                "fonts": [],
                "colors": [],
                "tech_hints": [],
                "forms": [],
                "body_excerpt": "Starter $0, Pro $19/mo.",
                "spa_js_rendered": False,
            }
        return {
            "final_url": "https://multi-ref.com",
            "domain": "multi-ref.com",
            "title": "Multi Ref — Home",
            "description": "AI design workspace.",
            "theme_color": "#0F172A",
            "fonts": ["Inter"],
            "colors": ["#0F172A", "#38BDF8"],
            "tech_hints": ["React", "Tailwind CSS"],
            "nav_items": ["Pricing"],
            "subpage_links": ["https://multi-ref.com/pricing"],
            "ctas": ["Try Free"],
            "forms": [],
            "headings": ["H1: Build Smarter"],
            "body_excerpt": "Workspace for designers.",
            "spa_js_rendered": False,
        }

    monkeypatch.setattr(web_info, "fetch_website_analysis", fake_page)
    monkeypatch.setattr(website_analyzer, "fetch_website_analysis", fake_page)

    note, meta = web_info.gather_live_context_note(
        "analyze https://multi-ref.com across pricing and home and write build prompt"
    )
    assert meta["kind"] == "website"
    assert meta["status"] == "ok"
    sources = meta["sources"]
    assert "Key Subpages Inspected" in note
    assert "Pricing Plans" in note
    urls = [s["url"] for s in sources]
    assert "https://multi-ref.com" in urls
    assert "https://multi-ref.com/pricing" in urls


