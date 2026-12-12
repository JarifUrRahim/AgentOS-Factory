"""The Builder: one ticket in, one HANDOFF out.

The Builder is the only seat that changes code, and it is built so that its
claim can be checked. It never edits the main checkout: it creates
`stage/<id>` as a worktree, lets the Executor work there, commits what the
Executor wrote, runs the Gatekeeper on that commit, and then says what
happened — including when the gate failed.

Three outcomes, and each one is honest:

* **done + gate green** -> a normal HANDOFF with the commit and the gate path;
* **done + gate red**   -> a HANDOFF that says so in `Known gaps`, so the
  Verifier rules FAIL instead of trusting the summary;
* **blocked**           -> no HANDOFF at all: a STATUS to the Conductor that
  says the stage could not be attempted, which is what a re-plan needs.

The class is deliberately BAND-free: it takes a `complete` function and a repo
path, so it can be tested (and run by hand) without a room.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from band_factory.executor import ExecResult, Executor
from band_factory.gatekeeper import Gatekeeper, GateResult
from band_factory.protocol import Handoff, Ticket
from band_factory.stages import record
from band_factory.worktrees import Worktrees


@dataclass
class BuildOutcome:
    stage: str
    committed: bool
    commit: str | None
    gate: GateResult | None
    handoff: Handoff | None
    status_text: str
    exec_result: ExecResult

    @property
    def green(self) -> bool:
        return bool(self.gate and self.gate.passed and self.gate.clean_passed)

    def handoff_text(self, mention: str = "@verifier") -> str:
        if self.handoff is None:
            return self.status_text
        return self.handoff.render(mention)


class Builder:
    def __init__(
        self,
        repo: Path,
        complete,
        *,
        ledger: Path | None = None,
        evidence_dir: Path | None = None,
        max_steps: int = 24,
    ):
        self.repo = Path(repo)
        self.complete = complete
        self.ledger = ledger
        self.worktrees = Worktrees(self.repo)
        self.gatekeeper = Gatekeeper(
            self.repo, evidence_dir=evidence_dir or self.repo / "runs" / "gates"
        )
        self.max_steps = max_steps

    def run_ticket(self, ticket: Ticket) -> BuildOutcome:
        path = self.worktrees.create(ticket.stage)
        record(self.ledger, "builder", "start", ticket.stage, attempt=ticket.attempt,
               worktree=str(path))

        executor = Executor(path, self.complete, max_steps=self.max_steps)
        result = executor.run(ticket)

        if result.blocked:
            record(self.ledger, "builder", "blocked", ticket.stage,
                   reason=result.summary[:300], steps=len(result.steps))
            return BuildOutcome(
                ticket.stage, False, None, None, None,
                f"@conductor STATUS {ticket.stage}: BLOCKED by the Builder after "
                f"{len(result.steps)} steps.\nReason: {result.summary}\n"
                f"Last actions: {'; '.join(result.transcript(5))}",
                result,
            )

        try:
            commit = self.worktrees.commit_all(
                ticket.stage, f"{ticket.stage}: {result.summary[:60]}"
            )
        except Exception as exc:  # nothing to commit is a real outcome, not a crash
            record(self.ledger, "builder", "no-commit", ticket.stage, reason=str(exc)[:200])
            return BuildOutcome(
                ticket.stage, False, None, None, None,
                f"@conductor STATUS {ticket.stage}: the Builder finished but wrote nothing "
                f"({exc}). A re-plan or a clearer ticket is needed.\n"
                f"Last actions: {'; '.join(result.transcript(8))}",
                result,
            )

        gate = self.gatekeeper.gate(ticket.stage, ticket.acceptance_test, path, commit)
        gate_path = self.gatekeeper.evidence_path(ticket.stage, ticket.attempt)
        record(self.ledger, "builder", "handoff", ticket.stage, commit=commit,
               gate_passed=bool(gate.passed and gate.clean_passed), gate=str(gate_path))

        gaps = [] if (gate.passed and gate.clean_passed) else [
            f"gate FAILED: `{gate.command}` exited {gate.exit_code} "
            f"(clean checkout exited {gate.clean_exit_code})"
        ]
        handoff = Handoff(
            stage=ticket.stage,
            commit=commit[:7],
            changed=[f"{p}" for p in (result.files_written or ["(see commit)"])][:10],
            commands=[f"$ {c}" for c in result.commands] or [f"$ {gate.command}"],
            gate=str(gate_path),
            gaps=gaps,
        )
        return BuildOutcome(ticket.stage, True, commit, gate, handoff, handoff.render(), result)


def diff_summary(repo: Path, commit: str, base: str = "main", limit: int = 4000) -> str:
    """The patch a Verifier reads: what changed, not what was claimed."""
    proc = subprocess.run(
        ["git", "diff", f"{base}...{commit}", "--stat", "--patch"],
        cwd=repo, capture_output=True, text=True,
    )
    text = (proc.stdout or proc.stderr or "").strip()
    return text[:limit] or "(empty diff)"
