import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND.parent
for p in (str(BACKEND), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ["TOOLS_ENABLED"] = "0"
os.environ["CONTROL_MODE"] = "readonly"
os.environ["ALFRED_TOKEN"] = ""

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app import db  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    db.init_db()
    return TestClient(app)


def test_health(client):
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_chat_validation(client):
    assert client.post("/api/v1/chat", json={}).status_code == 422
    assert client.post("/api/v1/chat",
                       json={"message": ""}).status_code == 422
    assert client.post(
        "/api/v1/chat",
        json={"message": "x" * 5000}).status_code == 422


def test_chat_success(client, monkeypatch):
    monkeypatch.setattr(
        "app.main.brain.ask", lambda prompt, history=None: "Hi there!")
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "test-brain")
    r = client.post("/api/v1/chat", json={"message": "hello alfred"})
    assert r.status_code == 200
    body = r.json()
    assert body["reply"] == "Hi there!"
    assert body["session_id"]
    assert body["backend"] == "test-brain"

    # history persisted and returned on next call
    r2 = client.post("/api/v1/chat",
                     json={"message": "again", "session_id": body["session_id"]})
    assert r2.status_code == 200


def test_chat_session_continuity(client, monkeypatch):
    seen_histories = []

    def fake_ask(prompt, history=None):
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


def test_chat_backend_failure(client, monkeypatch):
    def boom(prompt, history=None):
        raise RuntimeError("provider down")

    monkeypatch.setattr("app.main.brain.ask", boom)
    r = client.post("/api/v1/chat", json={"message": "hi"})
    assert r.status_code == 502


def test_chat_stream(client, monkeypatch):
    def fake_stream(prompt, history=None):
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
    monkeypatch.setattr("app.main.brain.ask", lambda p, h=None: "ok")
    monkeypatch.setattr("app.main.brain.backend_name", lambda: "t")
    sid = client.post("/api/v1/chat", json={"message": "hi"}).json()["session_id"]
    r = client.delete(f"/api/v1/chat/{sid}")
    assert r.json()["cleared"] >= 2
