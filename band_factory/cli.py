"""The factory's command line: plan, gate, replay.

Everything a seat does through BAND is also available to a human at a terminal,
because a factory you cannot run by hand is a factory you cannot debug.

    uv run python -m band_factory.cli plan jobs/demo.job            # rule planner
    uv run python -m band_factory.cli plan jobs/demo.job --llm      # LLM planner
    uv run python -m band_factory.cli gate --stage S1 \\
        --acceptance "pytest -q -> 2 passed" --worktree ../wt-s1 --evidence runs/demo/gates
    uv run python -m band_factory.cli replay runs/demo/LEDGER.jsonl --markdown runs/demo/RUN.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from band_factory.conductor import RulePlanner
from band_factory.gatekeeper import Gatekeeper, split_acceptance
from band_factory.planner_llm import LLMPlanner, cohere_complete, openai_complete
from band_factory.replay import load, markdown
from band_factory.stages import Stage


def cmd_plan(args: argparse.Namespace) -> int:
    job = Path(args.job).read_text(encoding="utf-8")
    if args.llm:
        complete = (
            cohere_complete(args.model)
            if args.provider == "cohere"
            else openai_complete(args.model)
        )
        planner = LLMPlanner(complete, fallback=RulePlanner())
    else:
        planner = RulePlanner()
    stages: list[Stage] = planner.plan(job)
    print(json.dumps([s.__dict__ for s in stages], indent=2, default=str))
    print(f"\n{len(stages)} stages, {sum(len(s.depends_on) for s in stages)} dependencies", file=sys.stderr)
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    command, expected = split_acceptance(args.acceptance)
    gate = Gatekeeper(
        Path(args.repo).resolve(),
        evidence_dir=Path(args.evidence),
        timeout_s=args.timeout,
    )
    worktree = Path(args.worktree).resolve()
    import subprocess

    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=worktree, capture_output=True, text=True, check=True
    ).stdout.strip()
    result = gate.gate(args.stage, args.acceptance, worktree, commit)
    path = gate.evidence_path(args.stage, args.attempt)
    print(result.verdict_line)
    print(f"evidence: {path}")
    return 0 if (result.passed and result.clean_passed) else 1


def cmd_replay(args: argparse.Namespace) -> int:
    entries = load(Path(args.ledger))
    if not entries:
        print(f"{args.ledger}: no events yet")
        return 1
    for entry in entries:
        print(entry.line())
    if args.markdown:
        Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown).write_text(markdown(entries, title=f"Factory run: {args.ledger}"), encoding="utf-8")
        print(f"wrote {args.markdown}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    from band_factory.dryrun import DryRun

    if args.provider == "manus":
        from band_factory.planner_llm import manus_complete

        complete = manus_complete(args.model or "gpt-6-sol", effort=args.effort)
    elif args.provider == "cohere":
        complete = cohere_complete(args.model or "command-a-03-2025")
    else:
        complete = openai_complete(args.model or "gpt-5.5")
    run = DryRun(Path(args.repo), Path(args.job), Path(args.run_dir), complete,
                 merge=not args.no_merge)
    for msg in run.run():
        print(f"\n=== {msg.sender} ===\n{msg.text.strip()}")
    transcript, report = run.write()
    print(f"\ntranscript: {transcript}\nreplay: {report}")
    print(f"board: {run.board.summary()}")
    return 0 if all(s == "MERGED" for s in run.board.summary().values()) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="band_factory", description="AgentOS Factory CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan", help="turn a job file into stages")
    p.add_argument("job")
    p.add_argument("--llm", action="store_true", help="use the LLM planner (falls back to rules)")
    p.add_argument("--provider", choices=["openai", "cohere"], default="openai")
    p.add_argument("--model", default="gpt-5.5")
    p.set_defaults(func=cmd_plan)

    g = sub.add_parser("gate", help="run an acceptance test and write evidence JSON")
    g.add_argument("--stage", required=True)
    g.add_argument("--acceptance", required=True)
    g.add_argument("--worktree", required=True)
    g.add_argument("--repo", default=".")
    g.add_argument("--evidence", default="runs/gates")
    g.add_argument("--attempt", type=int, default=1)
    g.add_argument("--timeout", type=int, default=600)
    g.set_defaults(func=cmd_gate)

    r = sub.add_parser("replay", help="rebuild a run from its ledger")
    r.add_argument("ledger")
    r.add_argument("--markdown", default=None)
    r.set_defaults(func=cmd_replay)

    d = sub.add_parser("demo", help="rehearse the whole factory offline, seats and all")
    d.add_argument("--repo", required=True, help="the repository the factory works on")
    d.add_argument("--job", required=True)
    d.add_argument("--run-dir", default="runs/demo")
    d.add_argument("--provider", choices=["manus", "openai", "cohere"], default="manus")
    d.add_argument("--model", default=None)
    d.add_argument("--effort", default="low", help="reasoning effort for the Manus backend")
    d.add_argument("--no-merge", action="store_true", help="leave stage branches unmerged")
    d.set_defaults(func=cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
