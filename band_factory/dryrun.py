"""A dry run of the whole factory with no room and no network: a rehearsal.

The seats talk in the room; this module plays the room. A human says RUN, the
Conductor answers with a TICKET, the Builder builds, the Verifier rules, the
Conductor merges and dispatches, the Scribe reports — every message is parsed
from its rendered text exactly as BAND would deliver it, so a bug in the
protocol shows up here, offline, in seconds instead of in front of judges.

    uv run python -m band_factory.cli demo --repo ../demo-repo --job jobs/demo.job

writes `runs/demo/TRANSCRIPT.md` (the room as it would be seen) and
`runs/demo/RUN.md` (the ledger replay).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from band_factory.builder import Builder
from band_factory.conductor import Conductor, RulePlanner
from band_factory.protocol import ProtocolError, Ticket, Verdict
from band_factory.replay import load, markdown
from band_factory.scribe import state_from_ledger
from band_factory.stages import Board
from band_factory.verifier import Verifier
from band_factory.worktrees import Worktrees


@dataclass
class RoomMessage:
    sender: str
    text: str


@dataclass
class DryRun:
    repo: Path
    job_file: Path
    run_dir: Path
    complete: object
    merge: bool = True
    max_messages: int = 40
    deterministic_verifier: bool = False
    transcript: list[RoomMessage] = field(default_factory=list)

    def __post_init__(self):
        self.repo = Path(self.repo).resolve()
        self.run_dir = Path(self.run_dir).resolve()
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.ledger = self.run_dir / "LEDGER.jsonl"
        self.evidence = self.run_dir / "gates"
        stages = RulePlanner().plan(Path(self.job_file).read_text(encoding="utf-8"))
        self.board = Board(stages, ledger_path=self.ledger)
        worktrees = Worktrees(self.repo, root=self.repo.parent) if self.merge else None
        if worktrees is not None:
            # A rehearsal always starts from a clean slate: no half-finished
            # stage branch from an earlier attempt may leak into this one.
            for stage in stages:
                worktrees.discard(stage.id)
        self.conductor = Conductor(self.board, worktrees=worktrees)
        self.builder = Builder(self.repo, self.complete, ledger=self.ledger,
                               evidence_dir=self.evidence)
        # Offline mode has no model, so the Verifier runs on its deterministic
        # rules alone: gate evidence, commit, diff, scope. That layer is the
        # one that can never be talked out of a red gate.
        reviewer = None if self.deterministic_verifier else self.complete
        self.verifier = Verifier(self.repo, reviewer, ledger=self.ledger)

    def post(self, sender: str, text: str) -> None:
        self.transcript.append(RoomMessage(sender, text))

    def run(self) -> list[RoomMessage]:
        decision = self.conductor.handle("RUN")
        self.post("Conductor", decision.text)

        for _ in range(self.max_messages):
            if decision.done:
                break
            decision = self._act_on(decision.text)
            if decision is None:
                break
            self.post("Conductor", decision.text)

        self.post("Scribe", state_from_ledger(self.ledger).render())
        return self.transcript

    def _act_on(self, text: str):
        """Whatever the Conductor just said, the addressed seat answers."""
        if "TICKET" in text:
            try:
                ticket = Ticket.parse(text)
            except ProtocolError:
                return None
            outcome = self.builder.run_ticket(ticket)
            self.post("Builder", outcome.handoff_text())
            if outcome.handoff is None:
                return None  # blocked: the Conductor needs a human or a re-plan
            review = self.verifier.review(outcome.handoff, ticket)
            self.post("Verifier", review.text())
            return self.conductor.handle(review.verdict.render())
        return None

    # -- artefacts -------------------------------------------------------
    def transcript_markdown(self) -> str:
        lines = ["# Factory dry run — the room as it would be seen", ""]
        for i, msg in enumerate(self.transcript, 1):
            lines += [f"**{i}. {msg.sender}**", "", "```text", msg.text.strip(), "```", ""]
        return "\n".join(lines)

    def write(self) -> tuple[Path, Path]:
        transcript_path = self.run_dir / "TRANSCRIPT.md"
        transcript_path.write_text(self.transcript_markdown(), encoding="utf-8")
        report_path = self.run_dir / "RUN.md"
        entries = load(self.ledger) if self.ledger.exists() else []
        report_path.write_text(markdown(entries, title="Factory dry run (ledger replay)"),
                               encoding="utf-8")
        return transcript_path, report_path
