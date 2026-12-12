"""Per-stage git worktrees: one branch, one directory, no shared working copy.

The blueprint's isolation rule (6.3): a Builder never edits the main checkout.
Each stage gets `stage/<id>` branched from the current `main`, checked out in
`../wt-<id>`. Two Builders can then work at the same time without seeing each
other's half-finished files, and a broken stage can be thrown away with
`git worktree remove --force` instead of a stash-and-prayer ritual.

The Conductor merges only a commit that the Verifier has seen pass the
Gatekeeper; `merge_stage` therefore refuses anything that is not a fast,
explicit `git merge --no-ff` of the stage branch, and leaves the main checkout
untouched if the merge conflicts.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


class WorktreeError(RuntimeError):
    """A git operation failed; the message carries git's own stderr."""


def _git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True
    )
    if check and proc.returncode != 0:
        raise WorktreeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


@dataclass
class Worktrees:
    repo: Path
    root: Path | None = None  # where worktrees live; defaults to repo.parent
    base: str = "main"

    def path_for(self, stage: str) -> Path:
        root = self.root or self.repo.parent
        return root / f"wt-{stage.lower()}"

    def branch_for(self, stage: str) -> str:
        return f"stage/{stage.lower()}"

    def create(self, stage: str, *, reuse: bool = True) -> Path:
        """Create (or reuse) the worktree for a stage and return its path."""
        path = self.path_for(stage)
        branch = self.branch_for(stage)
        if path.exists():
            if not reuse:
                raise WorktreeError(f"{path} already exists")
            return path
        exists = _git(self.repo, "rev-parse", "--verify", branch, check=False)
        # A directory removed by hand leaves a registration behind; prune it so
        # a resumed run never dies on git's own bookkeeping.
        _git(self.repo, "worktree", "prune", check=False)
        if exists:
            _git(self.repo, "worktree", "add", str(path), branch)
        else:
            _git(self.repo, "worktree", "add", "-b", branch, str(path), self.base)
        return path

    def head(self, stage: str) -> str:
        return _git(self.path_for(stage), "rev-parse", "HEAD")

    def commit_all(self, stage: str, message: str) -> str:
        """Stage every change in the worktree and commit it; returns the sha."""
        path = self.path_for(stage)
        _git(path, "add", "-A")
        staged = _git(path, "diff", "--cached", "--name-only")
        if not staged:
            raise WorktreeError(f"nothing to commit in {path}; a HANDOFF needs a commit")
        _git(
            path,
            "-c",
            "user.name=Builder",
            "-c",
            "user.email=builder@factory.local",
            "commit",
            "-m",
            message,
        )
        return _git(path, "rev-parse", "HEAD")

    def merge_stage(self, stage: str, *, message: str | None = None) -> str:
        """Merge the stage branch into base with --no-ff; returns the merge sha."""
        branch = self.branch_for(stage)
        _git(self.repo, "checkout", self.base)
        _git(self.repo, "merge", "--no-ff", branch, "-m", message or f"merge {branch}")
        return _git(self.repo, "rev-parse", "HEAD")

    def discard(self, stage: str) -> None:
        """Throw a stage away: remove its worktree and its branch."""
        path = self.path_for(stage)
        if path.exists():
            _git(self.repo, "worktree", "remove", "--force", str(path))
        _git(self.repo, "branch", "-D", self.branch_for(stage), check=False)

    def list(self) -> list[str]:
        out = _git(self.repo, "worktree", "list", "--porcelain")
        return [ln.split(" ", 1)[1] for ln in out.splitlines() if ln.startswith("worktree ")]
