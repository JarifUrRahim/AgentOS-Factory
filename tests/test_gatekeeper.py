"""Gatekeeper tests: real git repositories, real commands, no mocks."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from band_factory.gatekeeper import (
    GateError,
    Gatekeeper,
    split_acceptance,
    summarise,
)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository whose test suite passes only after the 'fix' file exists."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "check.sh").write_text(
        "#!/bin/sh\n"
        "if [ -f fixed.txt ]; then echo '1 passed'; exit 0; fi\n"
        "echo '1 failed'; exit 1\n"
    )
    (root / "check.sh").chmod(0o755)
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    return root


def test_split_acceptance():
    assert split_acceptance("pytest tests/test_health.py -q -> 2 passed") == (
        "pytest tests/test_health.py -q",
        "2 passed",
    )
    with pytest.raises(GateError, match="-> "):
        split_acceptance("pytest tests/test_health.py -q")


def test_gate_fails_before_the_fix(repo: Path, tmp_path: Path):
    gate = Gatekeeper(repo, evidence_dir=tmp_path / "evidence")
    result = gate.gate("S1", "./check.sh -> 1 passed", repo, git(repo, "rev-parse", "HEAD"))
    assert result.passed is False
    assert result.exit_code == 1
    assert result.clean_passed is False
    assert "FAIL" in result.verdict_line


def test_gate_passes_on_a_commit_that_fixes_it(repo: Path, tmp_path: Path):
    (repo / "fixed.txt").write_text("ok\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "fix")
    sha = git(repo, "rev-parse", "HEAD")

    gate = Gatekeeper(repo, evidence_dir=tmp_path / "evidence")
    result = gate.gate("S1", "./check.sh -> 1 passed", repo, sha)

    assert result.passed is True
    assert result.clean_passed is True, "the clean checkout must see the same commit"
    assert result.exit_code == 0
    assert "--- clean checkout ---" in result.tail

    evidence = json.loads((tmp_path / "evidence" / "s1-attempt1.json").read_text())
    assert evidence["commit"] == sha
    assert evidence["clean_passed"] is True
    assert evidence["command"] == "./check.sh"


def test_dirty_pass_is_caught_by_the_clean_checkout(repo: Path, tmp_path: Path):
    """A fix that was never committed passes locally and fails the gate."""
    (repo / "fixed.txt").write_text("uncommitted\n")
    gate = Gatekeeper(repo, evidence_dir=tmp_path / "evidence")
    result = gate.gate("S1", "./check.sh -> 1 passed", repo, git(repo, "rev-parse", "HEAD"))
    assert result.passed is True
    assert result.clean_passed is False
    assert "FAIL" in result.verdict_line, "a dirty-only pass must not read as a pass"


def test_expected_output_must_appear(repo: Path, tmp_path: Path):
    (repo / "fixed.txt").write_text("ok\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "fix")
    gate = Gatekeeper(repo, evidence_dir=tmp_path / "evidence")
    result = gate.gate("S1", "./check.sh -> 99 passed", repo, git(repo, "rev-parse", "HEAD"))
    assert result.passed is False, "exit 0 is not enough if the expected line is missing"


def test_non_worktree_is_refused(repo: Path, tmp_path: Path):
    gate = Gatekeeper(repo, evidence_dir=tmp_path / "evidence")
    bogus = tmp_path / "bogus"
    bogus.mkdir()
    with pytest.raises(GateError, match="not a git worktree"):
        gate.gate("S1", "./check.sh -> 1 passed", bogus, "abc1234")


def test_summarise_lists_every_stage(repo: Path, tmp_path: Path):
    gate = Gatekeeper(repo, evidence_dir=tmp_path / "evidence")
    r1 = gate.gate("S1", "./check.sh -> 1 passed", repo, git(repo, "rev-parse", "HEAD"))
    text = summarise([r1])
    assert text.startswith("S1: FAIL")
    assert summarise([]) == "no gates run yet"
