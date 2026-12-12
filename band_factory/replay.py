"""Replay: rebuild the whole factory run from LEDGER.jsonl alone.

The ledger is append-only JSON lines written by `Board._record` — dispatch,
handoff, verdict, merge — each with a UTC timestamp and an actor. This module
turns that file back into a board, a timeline and a Markdown report, so anyone
(including a hackathon judge who never watched the room) can see what happened
without trusting a summary written after the fact.

    uv run python -m band_factory.replay runs/demo/LEDGER.jsonl

prints the timeline; `--markdown out.md` writes the report that the submission
links to.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

ACTION_TO_STATUS = {
    "dispatch": "DISPATCHED",
    "handoff": "IMPLEMENTED",
    "verdict": "VERIFIED",  # FAIL verdicts are recorded with outcome=FAIL
    "merge": "MERGED",
}


@dataclass
class TimelineEntry:
    ts: str
    actor: str
    action: str
    stage: str
    detail: dict

    def line(self) -> str:
        extra = ", ".join(f"{k}={v}" for k, v in self.detail.items() if k != "stage")
        return f"{self.ts}  {self.actor:<10} {self.action:<9} {self.stage}" + (
            f"  ({extra})" if extra else ""
        )


def load(path: Path) -> list[TimelineEntry]:
    entries: list[TimelineEntry] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        row = json.loads(raw)
        entries.append(
            TimelineEntry(
                ts=row.get("ts", ""),
                actor=row.get("actor", "?"),
                action=row.get("action", "?"),
                stage=row.get("stage", "?"),
                detail={k: v for k, v in row.items() if k not in ("ts", "actor", "action", "stage")},
            )
        )
    return entries


def rebuild(entries: list[TimelineEntry]) -> dict[str, dict]:
    """stage id -> {status, attempts, commit, verdicts, repairs}"""
    board: dict[str, dict] = {}
    for e in entries:
        row = board.setdefault(
            e.stage, {"status": "PENDING", "attempts": 0, "commit": None, "passes": 0, "fails": 0}
        )
        if e.action == "dispatch":
            row["status"] = "DISPATCHED"
            row["attempts"] = e.detail.get("attempt", row["attempts"] + 1)
        elif e.action == "handoff":
            row["status"] = "IMPLEMENTED"
            row["commit"] = e.detail.get("commit", row["commit"])
        elif e.action == "verdict":
            if str(e.detail.get("outcome", "")).endswith("PASS"):
                row["status"] = "VERIFIED"
                row["passes"] += 1
            else:
                row["status"] = "FAILED"
                row["fails"] += 1
        elif e.action == "merge":
            row["status"] = "MERGED"
    return board


def markdown(entries: list[TimelineEntry], *, title: str = "Factory run") -> str:
    board = rebuild(entries)
    merged = [s for s, r in board.items() if r["status"] == "MERGED"]
    repairs = sum(r["fails"] for r in board.values())
    lines = [
        f"# {title}",
        "",
        f"- Stages: {len(board)}",
        f"- Merged: {len(merged)} ({', '.join(merged) or 'none'})",
        f"- Repair rounds: {repairs}",
        f"- Ledger events: {len(entries)}",
        "",
        "| Stage | Status | Attempts | Passes | Fails |",
        "|---|---|---|---|---|",
    ]
    for sid, row in board.items():
        lines.append(
            f"| {sid} | {row['status']} | {row['attempts']} | {row['passes']} | {row['fails']} |"
        )
    lines += ["", "## Timeline", "", "```"]
    lines += [e.line() for e in entries]
    lines += ["```", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Replay a factory ledger")
    parser.add_argument("ledger", type=Path)
    parser.add_argument("--markdown", type=Path, default=None)
    args = parser.parse_args(argv)

    entries = load(args.ledger)
    if not entries:
        print(f"{args.ledger}: no events yet")
        return 1
    for entry in entries:
        print(entry.line())
    if args.markdown:
        args.markdown.write_text(markdown(entries, title=f"Factory run: {args.ledger}"), encoding="utf-8")
        print(f"\nwrote {args.markdown}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
