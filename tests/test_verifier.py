"""Verifier tests: the model advises, the rules decide."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from band_factory.protocol import Finding, Handoff, Outcome, Severity, Ticket, Verdict
from band_factory.scribe import state_from_ledger
from band_factory.stages import record
from band_factory.verifier import Verifier


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def stage_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("base\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "stage/s1")
    (repo / "app.py").write_text("print('hi')\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "S1")
    return repo, git(repo, "rev-parse", "HEAD")


def evidence(path: Path, *, passed=True, clean=True) -> Path:
    path.write_text(json.dumps({
        "stage": "S1", "command": "pytest -q", "expected": "1 passed",
        "passed": passed, "exit_code": 0 if passed else 1,
        "clean_checkout": "/tmp/clean", "clean_exit_code": 0 if clean else 1,
        "clean_passed": clean,
    }))
    return path


def handoff(sha: str, gate: Path, gaps=()) -> Handoff:
    return Handoff("S1", sha[:7], ["app.py"], ["$ pytest -q -> 1 passed"], str(gate), list(gaps))


def test_green_gate_and_clean_review_is_a_pass(stage_repo, tmp_path):
    repo, sha = stage_repo
    gate = evidence(tmp_path / "gate.json")
    model = lambda _p: 'Sure!\n```json\n{"criteria": ["app.py prints hi"], "blockers": [], "risks": ["no tests"], "nits": []}\n```'
    review = Verifier(repo, model, ledger=tmp_path / "L.jsonl").review(handoff(sha, gate))
    assert review.verdict.outcome is Outcome.PASS
    assert [f.severity for f in review.verdict.findings] == [Severity.RISK]
    assert review.verdict.clean_checkout.startswith("yes")
    assert Verdict.parse(review.verdict.render()) == review.verdict
    assert '"action": "verdict"' in (tmp_path / "L.jsonl").read_text()


def test_model_blocker_is_a_fail(stage_repo, tmp_path):
    repo, sha = stage_repo
    gate = evidence(tmp_path / "gate.json")
    model = lambda _p: json.dumps({"criteria": ["read it"], "blockers": ["writes outside scope"]})
    review = Verifier(repo, model).review(handoff(sha, gate))
    assert review.verdict.outcome is Outcome.FAIL
    assert review.verdict.findings[0].severity is Severity.BLOCKER


def test_red_gate_fails_without_asking_the_model(stage_repo, tmp_path):
    repo, sha = stage_repo
    gate = evidence(tmp_path / "gate.json", passed=False)

    def model(_p):  # pragma: no cover - must never run
        raise AssertionError("the model must not be consulted when the gate is red")

    review = Verifier(repo, model).review(handoff(sha, gate))
    assert review.verdict.outcome is Outcome.FAIL
    assert "gate red" in review.verdict.findings[0].text


def test_missing_evidence_is_a_fail(stage_repo, tmp_path):
    repo, sha = stage_repo
    review = Verifier(repo, lambda _p: "{}").review(handoff(sha, tmp_path / "nope.json"))
    assert review.verdict.outcome is Outcome.FAIL
    assert "no gatekeeper evidence" in review.verdict.findings[0].text


def test_unknown_commit_is_a_fail(stage_repo, tmp_path):
    repo, _ = stage_repo
    gate = evidence(tmp_path / "gate.json")
    review = Verifier(repo, None).review(handoff("deadbee", gate))
    assert review.verdict.outcome is Outcome.FAIL
    assert "not in this repository" in review.verdict.findings[0].text


def test_scribe_state_matches_the_ledger(tmp_path):
    ledger = tmp_path / "L.jsonl"
    record(ledger, "conductor", "dispatch", "S1", attempt=1)
    record(ledger, "builder", "handoff", "S1", commit="abc1234", gate_passed=True)
    record(ledger, "verifier", "verdict", "S1", outcome="PASS")
    record(ledger, "conductor", "merge", "S1", commit="abc1234")
    record(ledger, "conductor", "dispatch", "S2", attempt=1)

    state = state_from_ledger(ledger)
    assert state.passed == ["S1"]
    assert any("S2" in r for r in state.open_risks)
    assert state.next_step == "S2"
    assert state.after_stage == "S2"


def test_ticket_is_optional_but_used(stage_repo, tmp_path):
    repo, sha = stage_repo
    gate = evidence(tmp_path / "gate.json")
    seen = {}
    def model(prompt):
        seen["prompt"] = prompt
        return "{}"
    ticket = Ticket("S1", 1, "print hi", "pytest -q -> 1 passed", "stage/s1", "app.py")
    Verifier(repo, model).review(handoff(sha, gate), ticket)
    assert "print hi" in seen["prompt"] and "pytest -q -> 1 passed" in seen["prompt"]
