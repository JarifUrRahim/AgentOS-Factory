"""The whole loop, offline: Conductor, Builder, Verifier and Scribe in one run."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from band_factory.dryrun import DryRun


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                          text=True).stdout.strip()


CHECK = """#!/bin/sh
if [ -f app/one.txt ]; then echo '1 passed'; else echo '0 passed'; exit 1; fi
"""

CHECK2 = """#!/bin/sh
if [ -f app/two.txt ] && [ -f app/one.txt ]; then echo '2 passed'; else echo '1 passed'; exit 1; fi
"""


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "app").mkdir()
    (repo / "app" / "__init__.py").write_text("")
    (repo / "check1.sh").write_text(CHECK)
    (repo / "check2.sh").write_text(CHECK2)
    for name in ("check1.sh", "check2.sh"):
        (repo / name).chmod(0o755)
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    return repo


def scripted_model_factory():
    """One write, then done — per goal, so the Executor loop terminates."""
    seen: dict[str, int] = {}

    def complete(prompt: str) -> str:
        if "criteria" in prompt:  # the Verifier's review prompt
            return json.dumps({"criteria": ["the diff matches the goal"], "blockers": []})
        for goal, path in (("Create app/one.txt", "app/one.txt"),
                           ("Create app/two.txt", "app/two.txt")):
            if f"Goal: {goal}" in prompt:
                seen[goal] = seen.get(goal, 0) + 1
                if seen[goal] == 1:
                    return json.dumps({"tool": "write", "path": path, "content": goal[-7:]})
                return json.dumps({"tool": "done", "summary": f"wrote {path}"})
        return json.dumps({"tool": "done", "summary": "nothing"})

    return complete


def test_two_stages_go_green_offline(tmp_path: Path):
    repo = make_repo(tmp_path)
    job = tmp_path / "demo.job"
    job.write_text(
        "S1 | Create app/one.txt | ./check1.sh -> 1 passed | app/\n"
        "S2 | Create app/two.txt | ./check2.sh -> 2 passed | app/ | S1\n"
    )
    run = DryRun(repo, job, tmp_path / "runs", scripted_model_factory())
    transcript = run.run()

    senders = [m.sender for m in transcript]
    assert senders[0] == "Conductor"
    assert "Builder" in senders and "Verifier" in senders and senders[-1] == "Scribe"
    assert run.board.summary() == {"S1": "MERGED", "S2": "MERGED"}
    # the work really landed on main, through a --no-ff merge
    assert (repo / "app" / "one.txt").exists() and (repo / "app" / "two.txt").exists()
    assert "merge stage/s2" in git(repo, "log", "--oneline", "-5")

    transcript_path, report_path = run.write()
    text = transcript_path.read_text()
    assert "TICKET S1 / attempt 1" in text and "VERDICT S1: PASS" in text
    assert "STATE" in text
    assert "MERGED" in report_path.read_text()


def test_a_wrong_diff_is_sent_back_then_blocked(tmp_path: Path):
    repo = make_repo(tmp_path)
    job = tmp_path / "demo.job"
    job.write_text("S1 | Create app/one.txt | ./check1.sh -> 1 passed | app/\n")

    def lazy_model(prompt: str) -> str:
        if "criteria" in prompt:
            return json.dumps({"criteria": ["no file"], "blockers": ["nothing was implemented"]})
        return json.dumps({"tool": "done", "summary": "did nothing"})

    run = DryRun(repo, job, tmp_path / "runs", lazy_model)
    run.run()
    # the Builder wrote nothing, so the first attempt is a STATUS, not a handoff
    assert run.board.summary()["S1"] in ("DISPATCHED", "FAILED", "BLOCKED")
    assert any("wrote nothing" in m.text for m in run.transcript)
