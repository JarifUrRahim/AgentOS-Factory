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
