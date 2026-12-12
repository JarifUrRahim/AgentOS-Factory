"""Worktree tests: isolation, commits, merge, discard."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from band_factory.worktrees import WorktreeError, Worktrees


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "app.py").write_text("print('base')\n")
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    return root


def test_create_isolated_worktree(repo: Path):
    wts = Worktrees(repo)
    path = wts.create("S1")
    assert path.exists()
    assert wts.branch_for("S1") == "stage/s1"
    assert (path / "app.py").exists()
    # a second create is idempotent
    assert wts.create("S1") == path


def test_two_stages_do_not_see_each_other(repo: Path):
    wts = Worktrees(repo)
    s1, s2 = wts.create("S1"), wts.create("S2")
    (s1 / "only_s1.txt").write_text("x")
    assert not (s2 / "only_s1.txt").exists()
    assert not (repo / "only_s1.txt").exists(), "the main checkout stays clean"


def test_commit_all_returns_a_sha(repo: Path):
    wts = Worktrees(repo)
    path = wts.create("S1")
    (path / "feature.py").write_text("ok\n")
    sha = wts.commit_all("S1", "S1: add feature")
    assert len(sha) == 40
    assert wts.head("S1") == sha


def test_commit_all_refuses_an_empty_change(repo: Path):
    wts = Worktrees(repo)
    wts.create("S1")
    with pytest.raises(WorktreeError, match="nothing to commit"):
        wts.commit_all("S1", "empty")


def test_merge_stage_lands_on_main(repo: Path):
    wts = Worktrees(repo)
    path = wts.create("S1")
    (path / "feature.py").write_text("ok\n")
    wts.commit_all("S1", "S1: add feature")
    merge_sha = wts.merge_stage("S1")
    assert git(repo, "rev-parse", "HEAD") == merge_sha
    assert (repo / "feature.py").exists()
    assert git(repo, "log", "-1", "--pretty=%p").count(" ") == 1, "a --no-ff merge has two parents"


def test_discard_removes_worktree_and_branch(repo: Path):
    wts = Worktrees(repo)
    path = wts.create("S1")
    assert path.exists()
    wts.discard("S1")
    assert not path.exists()
    assert git(repo, "branch", "--list", "stage/s1") == ""


def test_list_reports_worktrees(repo: Path):
    wts = Worktrees(repo)
    wts.create("S1")
    listed = wts.list()
    assert str(repo) in listed[0]
    assert any("wt-s1" in p for p in listed)
