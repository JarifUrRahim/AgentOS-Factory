"""The Gatekeeper: the only seat that decides whether a stage *actually* passes.

A ticket's acceptance test is a shell command plus an expected result, written
by the Architect as `<command> -> <expected>`. The Gatekeeper runs that command
in a git worktree, records what happened, and writes a JSON evidence file. The
Builder cannot mark its own homework: its HANDOFF is only a claim, and this
module is how the Verifier checks the claim.

Two rules make the evidence worth reading:

* the command is run twice — once in the stage worktree, once in a fresh
  `git worktree add` of the same commit (the clean-checkout re-run). A test
  that only passes on the Builder's dirty machine is a FAIL, and the JSON
  says so instead of hiding it;
* the exit code, the wall time and the last lines of output are kept verbatim,
  so a human judge can re-run the same command and get the same answer.

Everything here is deterministic and offline: no LLM, no BAND. That is the
point — the part of the factory that says "yes" must not be a language model.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

# `<command> -> <expected>` as written by the Architect in a job line.
_ACCEPTANCE = re.compile(r"^(?P<cmd>.+?)\s*->\s*(?P<expected>.+)$")

MAX_TAIL_LINES = 40


class GateError(RuntimeError):
    """The gate could not be run at all (bad command, missing worktree)."""


@dataclass(frozen=True)
class GateResult:
    stage: str
    command: str
    expected: str
    passed: bool
    exit_code: int
    duration_s: float
    tail: list[str]
    commit: str
    worktree: str
    clean_checkout: str
    clean_exit_code: int | None = None
    clean_passed: bool | None = None

    @property
    def verdict_line(self) -> str:
        state = "PASS" if self.passed and self.clean_passed else "FAIL"
        return (
            f"{self.stage}: {state} — `{self.command}` exited {self.exit_code} "
            f"in {self.duration_s:.1f}s; clean checkout exited {self.clean_exit_code}"
        )

    def to_json(self) -> dict:
        return asdict(self)


def split_acceptance(acceptance: str) -> tuple[str, str]:
    """`pytest tests/test_health.py -q -> 2 passed` -> (command, expected)."""
    m = _ACCEPTANCE.match(acceptance.strip())
    if not m:
        raise GateError(
            f"acceptance test must be '<command> -> <expected result>': {acceptance!r}"
        )
    return m.group("cmd").strip(), m.group("expected").strip()


def _run(command: str, cwd: Path, timeout_s: int) -> tuple[int, float, list[str]]:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        return 124, time.monotonic() - started, out.splitlines()[-MAX_TAIL_LINES:]
    output = (proc.stdout or "") + (proc.stderr or "")
    tail = [ln.rstrip() for ln in output.splitlines() if ln.strip()][-MAX_TAIL_LINES:]
    return proc.returncode, time.monotonic() - started, tail


def _matches_expected(tail: list[str], expected: str) -> bool:
    """The expected result is a substring of the output, or 'exit 0' shorthand."""
    text = "\n".join(tail).lower()
    want = expected.lower().strip()
    if want in ("exit 0", "0", "success"):
        return True  # the exit code is already checked by the caller
    return want in text


@dataclass
class Gatekeeper:
    repo: Path
    evidence_dir: Path
    timeout_s: int = 600
    clean_repo: Path | None = None
    """A second clone used for the clean-checkout re-run; defaults to `repo`."""

    def gate(self, stage: str, acceptance: str, worktree: Path, commit: str) -> GateResult:
        command, expected = split_acceptance(acceptance)
        if not (worktree / ".git").exists() and not (worktree / ".git").is_file():
            raise GateError(f"{worktree} is not a git worktree; run the Builder there first")

        code, duration, tail = _run(command, worktree, self.timeout_s)
        dirty_ok = code == 0 and _matches_expected(tail, expected)

        clean_root = self.clean_repo or self.repo
        clean_path = self._clean_checkout(clean_root, commit, stage)
        clean_code: int | None = None
        clean_ok: bool | None = None
        try:
            clean_code, _, clean_tail = _run(command, clean_path, self.timeout_s)
            clean_ok = clean_code == 0 and _matches_expected(clean_tail, expected)
            tail = tail + ["", "--- clean checkout ---", *clean_tail[-10:]]
        finally:
            self._drop_checkout(clean_root, clean_path)

        result = GateResult(
            stage=stage,
            command=command,
            expected=expected,
            passed=dirty_ok,
            exit_code=code,
            duration_s=round(duration, 2),
            tail=tail,
            commit=commit,
            worktree=str(worktree),
            clean_checkout=str(clean_path),
            clean_exit_code=clean_code,
            clean_passed=clean_ok,
        )
        self.write(result)
        return result

    # -- evidence --------------------------------------------------------
    def evidence_path(self, stage: str, attempt: int) -> Path:
        return self.evidence_dir / f"{stage.lower()}-attempt{attempt}.json"

    def write(self, result: GateResult, attempt: int = 1) -> Path:
        path = self.evidence_path(result.stage, attempt)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result.to_json(), indent=2), encoding="utf-8")
        return path

    # -- clean checkout --------------------------------------------------
    def _clean_checkout(self, repo: Path, commit: str, stage: str) -> Path:
        path = repo.parent / f".gate-clean-{stage.lower()}-{int(time.time())}"
        subprocess.run(
            ["git", "worktree", "add", "--detach", str(path), commit],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        )
        return path

    def _drop_checkout(self, repo: Path, path: Path) -> None:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(path)],
            cwd=repo,
            check=False,
            capture_output=True,
            text=True,
        )


def summarise(results: list[GateResult]) -> str:
    """One line per stage, for the Scribe's STATE message."""
    return "\n".join(r.verdict_line for r in results) or "no gates run yet"
