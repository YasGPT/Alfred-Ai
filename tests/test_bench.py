"""The 4-prompt model comparison: medians, chunk counts, and --compare output.

Every Gemini call is faked; nothing here touches the network.
"""

from unittest.mock import patch

import brain
import jarvis


def _row(model, prompt, attempts):
    ok = [a for a in attempts if a["error"] is None]
    return {
        "model": model,
        "prompt": prompt,
        "attempts": attempts,
        "ttft": brain._median(a["ttft"] for a in ok),
        "total": brain._median(a["total"] for a in ok),
        "chunks": brain._median(a["chunks"] for a in ok),
        "chars": brain._median(a["chars"] for a in ok),
        "ok": len(ok),
    }


# ---------- the comparison itself ----------

def test_the_four_prompts_cover_the_four_kinds():
    prompts = dict(brain.BENCH_PROMPTS)
    assert list(prompts) == ["reasoning", "factual", "friend", "tamil"]
    assert "four or five" in prompts["friend"].lower()
    assert "tamil" in prompts["tamil"].lower() or any(
        "\u0b80" <= ch <= "\u0bff" for ch in prompts["tamil"])


def test_the_four_models_asked_for_are_the_defaults():
    assert brain.BENCH_MODELS == [
        "gemini-3.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-3.7-flash",
        "gemini-3.8-flash",
    ]


def test_bench_model_counts_every_chunk_and_when_it_arrived(monkeypatch):
    def stream(prompt, history, model=None, timeout=30, **options):
        yield "one "
        yield "two "
        yield "three"

    monkeypatch.setattr(brain, "_chat_gemini_stream", stream)
    result = brain.bench_model("m", "q")
    assert result["chunks"] == 3
    assert len(result["chunk_times"]) == 3
    assert result["chunk_times"] == sorted(result["chunk_times"])
    assert result["ttft"] <= result["total"]


def test_one_chunk_answer_is_reported_as_one_chunk(monkeypatch):
    monkeypatch.setattr(brain, "_chat_gemini_stream",
                        lambda *a, **k: iter(["all at once"]))
    assert brain.bench_model("m", "q")["chunks"] == 1


# ---------- what the benchmark asks the API for ----------

class EmptyResp:
    def raise_for_status(self):
        return None

    def iter_lines(self):
        return iter([])


def test_bench_requests_no_voice_prompt_and_room_for_a_long_answer():
    captured = {}

    def post(url, **kwargs):
        captured.update(kwargs)
        return EmptyResp()

    with patch.object(brain.requests, "post", post):
        list(brain._chat_gemini_stream("q", None, model="m", system="",
                                       max_tokens=1024, temperature=0))
    body = captured["json"]
    assert "system_instruction" not in body          # no 1-3 sentence rule
    assert body["generationConfig"] == {"maxOutputTokens": 1024,
                                        "temperature": 0}


def test_normal_turns_still_use_the_voice_prompt():
    captured = {}

    def post(url, **kwargs):
        captured.update(kwargs)
        return EmptyResp()

    with patch.object(brain.requests, "post", post):
        list(brain._chat_gemini_stream("q", None, model="m"))
    body = captured["json"]
    assert body["system_instruction"]["parts"][0]["text"] == brain.SYSTEM_PROMPT
    assert body["generationConfig"] == {"maxOutputTokens": 150}


# ---------- the matrix ----------

def test_matrix_reports_the_median_and_skips_failed_runs(monkeypatch):
    replies = [
        {"error": None, "ttft": 1.0, "total": 5.0, "chunks": 1, "chars": 100},
        {"error": None, "ttft": 3.0, "total": 7.0, "chunks": 3, "chars": 120},
        {"error": "HTTPError: 503", "ttft": None, "total": 0.1,
         "chunks": 0, "chars": 0},
    ]
    seen = []

    def fake_bench(model, prompt, **options):
        seen.append(options)
        return dict(replies.pop(0), model=model, reply="x")

    monkeypatch.setattr(brain, "bench_model", fake_bench)
    rows = brain.bench_matrix(["gemini-m"], prompts=[("reasoning", "P")],
                              runs=3)
    row = rows[0]
    assert row["ok"] == 2
    assert row["ttft"] == 2.0
    assert row["total"] == 6.0
    assert row["chunks"] == 2
    assert len(row["attempts"]) == 3
    assert seen[0]["system"] == ""
    assert seen[0]["max_tokens"] == 1024
    assert seen[0]["temperature"] == 0


def test_matrix_calls_on_row_as_each_row_finishes(monkeypatch):
    def fake_bench(model, prompt, **options):
        return {"model": model, "error": None, "ttft": 1.0, "total": 2.0,
                "chunks": 1, "chars": 5, "reply": "x"}

    monkeypatch.setattr(brain, "bench_model", fake_bench)
    seen = []
    brain.bench_matrix(["a"], prompts=[("reasoning", "P"), ("factual", "Q")],
                       runs=1, on_row=seen.append)
    assert [row["prompt"] for row in seen] == ["reasoning", "factual"]


def test_median_is_none_when_every_run_failed(monkeypatch):
    monkeypatch.setattr(brain, "bench_model", lambda *a, **k: {
        "model": "m", "error": "boom", "ttft": None, "total": 0.1,
        "chunks": 0, "chars": 0, "reply": "",
    })
    row = brain.bench_matrix(["m"], prompts=[("reasoning", "P")], runs=2)[0]
    assert row["ok"] == 0
    assert row["ttft"] is None


# ---------- the --compare output ----------

def test_compare_mode_prints_medians_answers_chunks_and_failures(
        monkeypatch, capsys):
    rows = [
        _row("gemini-a", "reasoning", [
            {"error": None, "ttft": 1.0, "total": 4.0, "chunks": 6,
             "chars": 40, "reply": "Six chunks of answer."},
            {"error": None, "ttft": 3.0, "total": 6.0, "chunks": 8,
             "chars": 44, "reply": "Six chunks of answer."},
        ]),
        _row("gemini-a", "tamil", [
            {"error": "HTTPError: 503 Service Unavailable", "ttft": None,
             "total": 0.2, "chunks": 0, "chars": 0, "reply": ""},
        ]),
    ]

    def fake_matrix(models, runs=3, on_row=None):
        assert models == ["gemini-a"]
        assert runs == 2
        for row in rows:
            if on_row is not None:
                on_row(row)
        return rows

    monkeypatch.setattr(brain, "bench_matrix", fake_matrix)
    jarvis._compare_mode(["jarvis.py", "--compare", "gemini-a", "runs=2"])
    out = capsys.readouterr().out

    assert "ttft=2.00s" in out            # median of 1.0 and 3.0
    assert "total=5.00s" in out           # median of 4.0 and 6.0
    assert "chunks=7" in out              # median of 6 and 8
    assert "chars=42" in out
    assert "ok=2/2" in out
    assert "Six chunks of answer." in out
    assert "up to 8 pieces" in out
    assert "one piece" not in out
    assert "FAILED" in out
    assert "HTTPError: 503 Service Unavailable" in out
    assert "ok=2/3" in out                # per-model summary: 2 of 3 runs ok
