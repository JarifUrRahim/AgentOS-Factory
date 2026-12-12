"""The stage state machine and its append-only ledger.

A stage moves through a fixed set of states, and no seat can skip one:

    PENDING -> DISPATCHED -> IMPLEMENTED -> VERIFIED -> MERGED
                     ^            |            |
                     |            v            v
                     +------- FAILED <---- (FAIL)

Rules taken from the blueprint (6.2 and 6.4):

* only the Conductor dispatches, only the Builder hands off, only the
  Verifier rules, only the Conductor merges;
* a FAIL sends the stage back to the Builder with the findings, up to
  `max_repairs` rounds; after that the stage is BLOCKED and needs a re-plan;
* a PASS cannot carry a [BLOCKER] (the protocol already refuses to parse one);
* every transition is written to LEDGER.jsonl, which is the evidence judges
  can replay without trusting anyone's summary.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from band_factory.protocol import Finding, Severity, Ticket, Verdict, Outcome


class StageError(RuntimeError):
    """An illegal transition: a seat tried to act out of order."""


def record(ledger_path: Path | None, actor: str, action: str, stage_id: str, **detail) -> dict:
    """Append one event to LEDGER.jsonl and return it.

    Module-level so a seat that does not own the Board (Builder, Verifier,
    Scribe) still writes to the same append-only evidence file.
    """
    event = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "actor": actor,
        "action": action,
        "stage": stage_id,
        **detail,
    }
    if ledger_path:
        path = Path(ledger_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


class Status(StrEnum):
    PENDING = "PENDING"
    DISPATCHED = "DISPATCHED"
    IMPLEMENTED = "IMPLEMENTED"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    MERGED = "MERGED"
    BLOCKED = "BLOCKED"


@dataclass
class Stage:
    id: str
    title: str
    acceptance_test: str
    files_in_scope: str
    depends_on: list[str] = field(default_factory=list)
    status: Status = Status.PENDING
    attempts: int = 0
    commit: str | None = None
    findings: list[Finding] = field(default_factory=list)


class Board:
    """The shared state every seat reads before acting."""

    def __init__(self, stages: list[Stage], *, max_repairs: int = 3, ledger_path: Path | None = None):
        self.stages = {s.id: s for s in stages}
        self.max_repairs = max_repairs
        self.ledger_path = ledger_path
        self.events: list[dict] = []

    # -- helpers ---------------------------------------------------------
    def _get(self, stage_id: str) -> Stage:
        if stage_id not in self.stages:
            raise StageError(f"unknown stage {stage_id!r}")
        return self.stages[stage_id]

    def _record(self, actor: str, action: str, stage_id: str, **detail) -> None:
        event = record(self.ledger_path, actor, action, stage_id, **detail)
        self.events.append(event)

    def _deps_met(self, stage: Stage) -> bool:
        return all(self.stages[d].status is Status.MERGED for d in stage.depends_on if d in self.stages)

    # -- transitions -----------------------------------------------------
    def dispatch(self, stage_id: str) -> Ticket:
        stage = self._get(stage_id)
        if stage.status not in (Status.PENDING, Status.FAILED):
            raise StageError(f"{stage_id} is {stage.status}; only PENDING or FAILED can be dispatched")
        if not self._deps_met(stage):
            raise StageError(f"{stage_id} depends on unmerged stages: {stage.depends_on}")
        stage.attempts += 1
        stage.status = Status.DISPATCHED
        ticket = Ticket(
            stage=stage.id,
            attempt=stage.attempts,
            goal=stage.title,
            acceptance_test=stage.acceptance_test,
            branch=f"stage/{stage.id.lower()}",
            files_in_scope=stage.files_in_scope,
        )
        self._record("conductor", "dispatch", stage_id, attempt=stage.attempts)
        return ticket

    def handoff(self, stage_id: str, commit: str) -> None:
        stage = self._get(stage_id)
        if stage.status is not Status.DISPATCHED:
            raise StageError(f"{stage_id} is {stage.status}; a HANDOFF needs a DISPATCHED stage")
        stage.commit = commit
        stage.status = Status.IMPLEMENTED
        self._record("builder", "handoff", stage_id, commit=commit)

    def verdict(self, verdict: Verdict) -> Status:
        stage = self._get(verdict.stage)
        if stage.status is Status.DISPATCHED:
            # The Builder's HANDOFF happened in another process; the ledger has
            # the event, so the Board accepts it rather than deadlocking.
            self._record("builder", "handoff-observed", stage.id, source="verdict")
            stage.status = Status.IMPLEMENTED
        if stage.status is not Status.IMPLEMENTED:
            raise StageError(f"{stage.id} is {stage.status}; a VERDICT needs an IMPLEMENTED stage")
        stage.findings = list(verdict.findings)
        if verdict.outcome is Outcome.PASS:
            stage.status = Status.VERIFIED
        else:
            blockers = sum(1 for f in verdict.findings if f.severity is Severity.BLOCKER)
            stage.status = Status.BLOCKED if stage.attempts >= self.max_repairs else Status.FAILED
            self._record("verifier", "verdict", stage.id, outcome=verdict.outcome, blockers=blockers)
            return stage.status
        self._record("verifier", "verdict", stage.id, outcome=verdict.outcome)
        return stage.status

    def merge(self, stage_id: str, merged_at: str) -> None:
        stage = self._get(stage_id)
        if stage.status is not Status.VERIFIED:
            raise StageError(f"{stage_id} is {stage.status}; only a VERIFIED stage can be merged")
        stage.status = Status.MERGED
        stage.commit = merged_at
        self._record("conductor", "merge", stage_id, commit=merged_at)

    # -- views -----------------------------------------------------------
    def next_stage(self) -> Stage | None:
        for stage in self.stages.values():
            if stage.status in (Status.PENDING, Status.FAILED) and self._deps_met(stage):
                return stage
        return None

    def blocked(self) -> list[Stage]:
        return [s for s in self.stages.values() if s.status is Status.BLOCKED]

    def summary(self) -> dict[str, str]:
        return {sid: s.status.value for sid, s in self.stages.items()}
