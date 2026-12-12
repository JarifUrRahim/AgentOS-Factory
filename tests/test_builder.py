"""Builder tests: real git repository, scripted model, real gate."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from band_factory.builder import Builder, diff_summary
from band_factory.protocol import Ticket


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "check.sh").write_text(
        "#!/bin/sh\nif [ -f app/ok.txt ]; then echo '1 passed'; exit 0; fi\necho '1 failed'; exit 1\n"
    )
    (root / "check.sh").chmod(0o755)
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    return root


def ticket() -> Ticket:
    return Ticket("S1", 1, "Create app/ok.txt", "./check.sh -> 1 passed", "stage/s1",
                  "app/ok.txt")


def script(*actions: dict):
    queue = [json.dumps(a) for a in actions]
    return lambda _p: queue.pop(0) if queue else json.dumps({"tool": "done", "summary": "x"})


def test_green_ticket_produces_a_handoff(repo: Path, tmp_path: Path):
    builder = Builder(repo, script(
        {"tool": "write", "path": "app/ok.txt", "content": "fine\n"},
        {"tool": "run", "command": "./check.sh"},
        {"tool": "done", "summary": "added app/ok.txt"},
    ), ledger=tmp_path / "LEDGER.jsonl", evidence_dir=tmp_path / "gates")

    outcome = builder.run_ticket(ticket())

    assert outcome.committed and outcome.green
    assert outcome.handoff is not None
    text = outcome.handoff_text()
    assert text.startswith("@verifier HANDOFF S1")
    assert "Known gaps / deviations: none" in text
    assert "Gate: " in text
    # the main checkout is untouched; the work lives on the stage branch
    assert not (repo / "app" / "ok.txt").exists()
    assert git(repo, "log", "--oneline", "stage/s1").count("\n") >= 1
    ledger = (tmp_path / "LEDGER.jsonl").read_text()
    assert '"action": "handoff"' in ledger and '"gate_passed": true' in ledger


def test_red_gate_is_reported_as_a_gap(repo: Path, tmp_path: Path):
    builder = Builder(repo, script(
        {"tool": "write", "path": "app/ok.txt", "content": "wrong content\n"},
        {"tool": "done", "summary": "added the file"},
    ), ledger=tmp_path / "LEDGER.jsonl", evidence_dir=tmp_path / "gates")

    # acceptance expects a line the check script never prints
    bad = Ticket("S1", 1, "Create app/ok.txt", "./check.sh -> 9 passed", "stage/s1", "app/ok.txt")
    outcome = builder.run_ticket(bad)
    assert outcome.committed and not outcome.green
    assert outcome.handoff.gaps and "gate FAILED" in outcome.handoff.gaps[0]
    assert '"gate_passed": false' in (tmp_path / "LEDGER.jsonl").read_text()


def test_blocked_builder_sends_a_status_not_a_handoff(repo: Path, tmp_path: Path):
    blocked = {"tool": "done", "summary": "BLOCKED: the repository has no test runner"}
    builder = Builder(repo, script(blocked, blocked),
                      ledger=tmp_path / "LEDGER.jsonl", evidence_dir=tmp_path / "gates")

    outcome = builder.run_ticket(ticket())
    assert not outcome.committed
    assert outcome.handoff is None
    assert outcome.status_text.startswith("@conductor STATUS S1: BLOCKED")
    assert '"action": "blocked"' in (tmp_path / "LEDGER.jsonl").read_text()


def test_no_files_written_is_reported(repo: Path, tmp_path: Path):
    builder = Builder(repo, script({"tool": "list", "path": "."},
                                   {"tool": "done", "summary": "nothing to do"}),
                      ledger=tmp_path / "LEDGER.jsonl", evidence_dir=tmp_path / "gates")
    outcome = builder.run_ticket(ticket())
    assert not outcome.committed
    assert "wrote nothing" in outcome.status_text


def test_diff_summary_shows_the_patch(repo: Path, tmp_path: Path):
    (repo / "app").mkdir()
    (repo / "app" / "x.txt").write_text("hello\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "add x")
    sha = git(repo, "rev-parse", "HEAD")
    text = diff_summary(repo, sha, base="HEAD~1")
    assert "app/x.txt" in text and "hello" in text
