"""Planner tests: validation of bad plans, retry, fallback, prompt shape."""

from __future__ import annotations

import json

import pytest

from band_factory.conductor import RulePlanner
from band_factory.planner_llm import LLMPlanner, PlanError, validate_plan

GOOD = [
    {
        "id": "S1",
        "title": "Health endpoint",
        "acceptance_test": "pytest tests/test_health.py -q -> 2 passed",
        "files_in_scope": "app/, tests/test_health.py",
        "depends_on": [],
    },
    {
        "id": "S2",
        "title": "Login",
        "acceptance_test": "pytest tests/test_login.py -q -> 4 passed",
        "files_in_scope": "app/auth/",
        "depends_on": ["S1"],
    },
]


def reply(rows) -> str:
    return "```json\n" + json.dumps(rows) + "\n```"


def test_valid_plan_becomes_stages():
    stages = validate_plan(GOOD)
    assert [s.id for s in stages] == ["S1", "S2"]
    assert stages[1].depends_on == ["S1"]


def test_bare_json_without_fence_is_accepted():
    planner = LLMPlanner(lambda _p: json.dumps(GOOD))
    assert len(planner.plan("job")) == 2


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda rows: rows[0].update(acceptance_test="pytest -q"), "-> "),
        (lambda rows: rows[1].update(depends_on=["S9"]), "unknown stage"),
        (lambda rows: rows[1].update(depends_on=["S2"]), "depends on itself"),
        (lambda rows: rows[1].update(id="S1", depends_on=[]), "duplicate stage id"),
        (lambda rows: rows[0].update(files_in_scope=""), "files_in_scope"),
        (lambda rows: rows[0].update(title=""), "title"),
    ],
)
def test_bad_plans_are_refused(mutate, match):
    rows = json.loads(json.dumps(GOOD))
    mutate(rows)
    with pytest.raises(PlanError, match=match):
        validate_plan(rows)


def test_cycle_is_refused():
    rows = json.loads(json.dumps(GOOD))
    rows[0]["depends_on"] = ["S2"]
    with pytest.raises(PlanError, match="cycle"):
        validate_plan(rows)


def test_too_many_stages_is_refused():
    rows = json.loads(json.dumps(GOOD)) * 5
    for i, row in enumerate(rows):
        row["id"] = f"S{i}"
        row["depends_on"] = []
    with pytest.raises(PlanError, match="at most"):
        validate_plan(rows)


def test_bad_output_is_retried_then_falls_back():
    calls = []

    def flaky(prompt: str) -> str:
        calls.append(prompt)
        return "I think we should start with a database" if len(calls) == 1 else reply(GOOD)

    planner = LLMPlanner(flaky)
    stages = planner.plan("job")
    assert len(stages) == 2
    assert len(calls) == 2
    assert "rejected" in calls[1], "the second prompt must carry the validation error"


def test_fallback_planner_after_exhausted_retries():
    job = "S1 | Health | pytest -q -> 1 passed | app/\n"
    planner = LLMPlanner(lambda _p: "no json here", fallback=RulePlanner())
    stages = planner.plan(job)
    assert [s.id for s in stages] == ["S1"]


def test_no_fallback_raises():
    planner = LLMPlanner(lambda _p: "still not json", attempts=2)
    with pytest.raises(PlanError, match="failed after retries"):
        planner.plan("job")


def test_prompt_carries_the_job():
    seen = {}

    def capture(prompt: str) -> str:
        seen["prompt"] = prompt
        return reply(GOOD)

    LLMPlanner(capture).plan("Users must be able to log in with email and password")
    assert "Users must be able to log in" in seen["prompt"]
    assert "JSON only" in seen["prompt"]


def test_default_complete_requires_a_key(monkeypatch):
    from band_factory import planner_llm

    monkeypatch.setenv("FACTORY_BACKEND", "cohere")
    monkeypatch.setattr(planner_llm, "_manus_available", lambda: False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("COHERE_API_KEY", raising=False)
    with pytest.raises(PlanError, match="no planner backend"):
        planner_llm.default_complete()


def test_default_complete_prefers_manus_when_the_runtime_is_there(monkeypatch):
    from band_factory import planner_llm

    monkeypatch.setenv("FACTORY_BACKEND", "manus")
    monkeypatch.setattr(planner_llm, "_manus_available", lambda: True)
    complete = planner_llm.default_complete()
    assert complete.__qualname__.startswith("manus_complete")


def test_default_complete_prefers_openai(monkeypatch):
    from band_factory.planner_llm import default_complete

    monkeypatch.setenv("FACTORY_BACKEND", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("COHERE_API_KEY", "co-test")
    assert callable(default_complete())


def test_local_complete_speaks_openai_compatible_http(monkeypatch):
    """An open-weight server on this machine: vLLM, Ollama, llama.cpp, LM Studio."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen["path"] = self.path
            seen["model"] = body["model"]
            payload = json.dumps({"choices": [{"message": {"content": "hello"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        from band_factory.planner_llm import local_complete

        base = f"http://127.0.0.1:{server.server_address[1]}/v1"
        complete = local_complete("qwen2.5-coder:7b", base_url=base)
        assert complete("hi") == "hello"
        assert seen == {"path": "/v1/chat/completions", "model": "qwen2.5-coder:7b"}
    finally:
        server.shutdown()


def test_local_complete_reports_an_unreachable_server():
    from band_factory.planner_llm import PlanError, local_complete

    complete = local_complete("any", base_url="http://127.0.0.1:9/v1", timeout_s=1)
    try:
        complete("hi")
    except PlanError as exc:
        assert "unreachable" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected PlanError")


def _serve(replies: list[dict], seen: list[dict]):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            payload = json.dumps({"choices": [replies.pop(0)]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/v1"


def test_local_complete_asks_for_json_only_replies(monkeypatch):
    """Small open-weight models drift into prose; ask the server to constrain the reply."""
    seen: list[dict] = []
    server, base = _serve([{"message": {"content": '{"tool": "list"}'}, "finish_reason": "stop"}], seen)
    try:
        from band_factory.planner_llm import local_complete

        complete = local_complete("m", base_url=base)
        assert complete("hi") == '{"tool": "list"}'
        assert seen[0]["response_format"] == {"type": "json_object"}
        assert seen[0]["temperature"] == 0
    finally:
        server.shutdown()

    # a server that rejects `response_format` can be served with the opt-out
    plain: list[dict] = []
    server2, base2 = _serve([{"message": {"content": "plain"}, "finish_reason": "stop"}], plain)
    try:
        from band_factory.planner_llm import local_complete

        monkeypatch.setenv("FACTORY_JSON_MODE", "0")
        assert local_complete("m", base_url=base2)("hi") == "plain"
        assert "response_format" not in plain[0]
    finally:
        server2.shutdown()


def test_local_complete_rejects_a_cut_off_reply(monkeypatch):
    seen: list[dict] = []
    server, base = _serve([{"message": {"content": '{"tool": "wri'}, "finish_reason": "length"}], seen)
    try:
        from band_factory.planner_llm import PlanError, local_complete

        complete = local_complete("m", base_url=base, max_tokens=2000)
        try:
            complete("hi")
        except PlanError as exc:
            assert "ran out of tokens (2000)" in str(exc)
        else:
            raise AssertionError("a truncated reply must not pass as an answer")
    finally:
        server.shutdown()


def test_default_complete_honours_the_open_weight_backend(monkeypatch):
    from band_factory import planner_llm

    monkeypatch.setenv("FACTORY_BACKEND", "local")
    monkeypatch.setenv("FACTORY_MODEL", "qwen2.5-coder:7b")
    monkeypatch.setattr(planner_llm, "local_complete",
                        lambda model, **kw: ("local", model))
    assert planner_llm.default_complete() == ("local", "qwen2.5-coder:7b")
