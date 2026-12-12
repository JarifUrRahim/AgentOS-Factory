"""The Conductor: the only seat allowed to dispatch and to merge.

The Conductor holds no code of its own. It reads the Board, and every room
message turns into exactly one decision:

* a job arrives          -> plan the stages (via a Planner) and dispatch S1
* a VERDICT arrives      -> PASS: merge, then dispatch the next stage
                            FAIL: the stage is already back with the Builder
                            BLOCKED: stop and ask for a re-plan
* nothing to dispatch    -> report the final STATE to the room

The Planner is a Protocol, exactly like AgentOS's kernel: the deterministic
rule planner can be swapped for an LLM planner without touching this class.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from band_factory.protocol import (
    Outcome,
    ProtocolError,
    StateUpdate,
    Ticket,
    Verdict,
    parse_any,
    strip_mentions,
)
from band_factory.stages import Board, Stage, StageError, Status


class Planner(Protocol):
    """Turns a job statement into ordered stages."""

    def plan(self, job: str) -> list[Stage]: ...


@dataclass(frozen=True)
class Decision:
    """What the Conductor wants said in the room, and to whom."""

    text: str
    done: bool = False


class Conductor:
    def __init__(self, board: Board, *, merged_marker: str = "HEAD", worktrees=None,
                 planner: Planner | None = None):
        self.board = board
        self.merged_marker = merged_marker
        self.worktrees = worktrees
        self.planner = planner

    # -- a free-form request ---------------------------------------------
    def start_job(self, text: str) -> Decision:
        """A human typed a task instead of RUN: plan it and dispatch stage one.

        This is what makes the factory usable by someone who has never seen a
        job file: the request itself becomes the plan.
        """
        if self.planner is None:
            return Decision("Conductor: no planner is wired, so I cannot plan that. Send RUN.")
        from band_factory.planner_llm import PlanError

        try:
            stages = self.planner.plan(text)
        except (PlanError, ValueError) as exc:
            return Decision(f"Conductor: I could not turn that into stages — {exc}")
        self.board = Board(stages, ledger_path=self.board.ledger_path)
        plan = "\n".join(f"  {s.id}: {s.title} -> {s.acceptance_test}" for s in stages)
        return self.dispatch_next(
            f"Planned {len(stages)} stage(s) from your request:\n{plan}\n"
        )

    # -- room-facing -----------------------------------------------------
    def handle(self, message: str) -> Decision:
        """One inbound room message -> one outbound decision.

        An out-of-order message (a VERDICT for a stage this Board never
        dispatched, a second RUN while a stage is in flight) is answered with a
        sentence, not an exception: a seat that crashes loses the room.
        """
        try:
            return self._handle(message)
        except StageError as exc:
            return Decision(f"Conductor: that message is out of order — {exc}")

    def _handle(self, message: str) -> Decision:
        if strip_mentions(message).strip().upper().startswith(("RUN", "PLAN")):
            return self.dispatch_next("Board is ready.")
        try:
            parsed = parse_any(message)
        except ProtocolError:
            return Decision(
                "Conductor: I only act on TICKET, HANDOFF, VERDICT or STATE. "
                "Send me a VERDICT from the Verifier, a STATE from the Scribe, or RUN to start."
            )

        if isinstance(parsed, Verdict):
            return self.on_verdict(parsed)
        if isinstance(parsed, StateUpdate):
            return Decision(self.state_report(parsed.after_stage))
        # A HANDOFF belongs to the Verifier; the Conductor stays out of the way.
        return Decision("")

    def on_verdict(self, verdict: Verdict) -> Decision:
        status = self.board.verdict(verdict)

        if status is Status.BLOCKED:
            blocked = verdict.stage
            return Decision(
                f"@architect RE-PLAN {blocked} after {self.board.stages[blocked].attempts} attempts. "
                f"Blockers: {'; '.join(f.text for f in verdict.findings)}. "
                "Split it smaller or change the approach, then send a new TICKET."
            )

        if status is Status.FAILED:
            ticket = self.board.dispatch(verdict.stage)
            return Decision(
                f"@builder Repair round {ticket.attempt} for {verdict.stage}. "
                f"Findings to answer: {'; '.join(f.render() for f in verdict.findings)}\n\n"
                + ticket.render()
            )

        # PASS
        stage = self.board.stages[verdict.stage]
        merged_at = self.merged_marker
        if self.worktrees is not None:
            try:
                merged_at = self.worktrees.merge_stage(stage.id)[:7]
            except Exception as exc:  # noqa: BLE001 - a conflicted merge is a decision, not a crash
                return Decision(
                    f"@architect RE-PLAN {stage.id}: the merge of stage/{stage.id.lower()} "
                    f"conflicted ({str(exc)[:200]}). Split the stage or rebase it."
                )
        else:
            merged_at = (stage.commit or merged_at)[:7]
        self.board.merge(stage.id, merged_at)
        return self.dispatch_next(f"{stage.id} merged at {merged_at}.")

    # -- planning --------------------------------------------------------
    def dispatch_next(self, prefix: str = "") -> Decision:
        stage = self.board.next_stage()
        if stage is None:
            if self.board.blocked():
                names = ", ".join(s.id for s in self.board.blocked())
                return Decision(f"{prefix} Blocked: {names}. A re-plan is needed.", done=False)
            in_flight = [
                s.id
                for s in self.board.stages.values()
                if s.status in (Status.DISPATCHED, Status.IMPLEMENTED)
            ]
            if in_flight:
                return Decision(
                    f"{prefix} Nothing to dispatch: {', '.join(in_flight)} is already in flight. "
                    "Waiting for the Verifier's VERDICT."
                )
            return Decision(f"{prefix} All stages merged.\n{self.state_report()}", done=True)
        ticket = self.board.dispatch(stage.id)
        return Decision(f"{prefix}\n\n{ticket.render()}")

    # -- reporting -------------------------------------------------------
    def state_report(self, after_stage: str | None = None) -> str:
        passed = [s.id for s in self.board.stages.values() if s.status is Status.MERGED]
        risks = [f"{s.id}: {s.findings[0].text}" for s in self.board.blocked() if s.findings]
        nxt = self.board.next_stage()
        in_flight = [
            s
            for s in self.board.stages.values()
            if s.status in (Status.DISPATCHED, Status.IMPLEMENTED)
        ]
        if nxt is not None:
            next_step = f"{nxt.id} ({nxt.title})"
        elif in_flight:
            stage = in_flight[0]
            next_step = f"{stage.id} in progress ({stage.status.value.lower()})"
        else:
            next_step = "none"
        return StateUpdate(
            after_stage=after_stage or (passed[-1] if passed else "planning"),
            passed=passed,
            open_risks=risks,
            next_step=next_step,
            budget_used="n/a (not wired to AgentOS yet)",
        ).render()


class RulePlanner:
    """A deterministic planner: one vertical slice per line of the job file.

    Line format: `<id> | <title> | <acceptance test> | <files in scope> [| depends on S1,S2]`
    """

    def plan(self, job: str) -> list[Stage]:
        stages: list[Stage] = []
        for raw in job.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split("|")]
            if len(parts) < 4:
                raise ValueError(f"stage line needs 4 fields: {line!r}")
            depends = [d.strip() for d in parts[4].split(",")] if len(parts) > 4 and parts[4] else []
            stages.append(
                Stage(parts[0], parts[1], parts[2], parts[3], depends_on=depends)
            )
        if not stages:
            raise ValueError("job has no stages")
        return stages
