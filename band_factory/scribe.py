"""The Scribe: the room's memory. It writes no code and judges nothing.

Its one job is to turn LEDGER.jsonl — the append-only evidence file that every
other seat writes — into the STATE message the Conductor and the humans read.
Because it derives from the ledger and not from anyone's claim, a STATE cannot
be more optimistic than the events that produced it.
"""

from __future__ import annotations

from pathlib import Path

from band_factory import replay
from band_factory.protocol import StateUpdate
from band_factory.stages import record

_OPEN = {"DISPATCHED": "in flight", "IMPLEMENTED": "awaiting verdict", "FAILED": "failed, repairing"}
_CLOSED = {"MERGED", "VERIFIED"}


def state_from_ledger(ledger: Path, *, next_step: str | None = None) -> StateUpdate:
    entries = replay.load(Path(ledger)) if Path(ledger).exists() else []
    board = replay.rebuild(entries)

    passed = [sid for sid, row in board.items() if row["status"] in _CLOSED]
    risks = [
        f"{sid} {_OPEN[row['status']]} (fails={row['fails']})"
        for sid, row in board.items()
        if row["status"] in _OPEN
    ]
    if next_step is None:
        pending = [sid for sid, row in board.items() if row["status"] not in _CLOSED]
        next_step = pending[0] if pending else ("all stages merged" if passed else "planning")

    after = entries[-1].stage if entries else "planning"
    return StateUpdate(
        after_stage=after,
        passed=passed,
        open_risks=risks,
        next_step=next_step,
        budget_used=f"{len(entries)} ledger events",
    )


def state_text(ledger: Path, *, next_step: str | None = None, mention: str = "@conductor") -> str:
    state = state_from_ledger(ledger, next_step=next_step)
    record(ledger, "scribe", "state", state.after_stage,
           passed=state.passed, open_risks=state.open_risks)
    return state.render(mention)
