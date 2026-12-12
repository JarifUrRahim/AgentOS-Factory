"""The Verifier: a HANDOFF in, a VERDICT out — and never on the Builder's word.

A HANDOFF is a claim. The Verifier checks it against three things it can see
for itself: the gatekeeper's JSON evidence, the actual patch in git, and the
acceptance test in the ticket. The LLM is only asked the part that needs
judgement — "does this diff do what the goal says, and what would break it" —
and its answer is wrapped in deterministic rules:

* gate red (including a red clean checkout) -> FAIL with a BLOCKER, always,
  whatever the model thinks;
* no evidence file, no commit, or a commit the repository does not know
  -> FAIL with a BLOCKER, because a claim that cannot be checked is not a pass;
* a PASS can never carry a BLOCKER, and a FAIL must carry at least one, so
  `Verdict.validate()` holds on every path.

The class is BAND-free: it takes a `complete` function and a repo path.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from band_factory.builder import diff_summary
from band_factory.protocol import (
    Finding,
    Handoff,
    Outcome,
    Severity,
    Ticket,
    Verdict,
)
from band_factory.stages import record

REVIEW_PROMPT = """You are the Verifier in a software factory. You are given a \
ticket's goal and acceptance test, the diff the Builder committed, and the \
gatekeeper's evidence (an automated check that must pass on both the stage \
worktree and a clean checkout). The gate has already passed; your job is \
judgement, not re-running it.

Goal: {goal}
Acceptance test: {acceptance}
Gate evidence: {gate}

Diff:
{diff}

Answer with one JSON object and nothing else:
{{"criteria": ["one line per acceptance criterion: what you checked and what you saw"],
  "blockers": ["reasons this must not be merged"],
  "risks": ["things that may bite later"],
  "nits": ["cosmetic"]}}
Be strict about scope: code that touches files outside the ticket is a blocker.
"""


@dataclass
class Review:
    verdict: Verdict
    evidence: dict
    diff: str

    def text(self, mention: str = "@conductor") -> str:
        return self.verdict.render(mention)


def _git(repo: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    return proc.returncode, (proc.stdout or proc.stderr).strip()


def load_evidence(path: str | Path | None) -> dict:
    if not path:
        return {}
    p = Path(path)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _json_object(raw: str) -> dict:
    """Pull the first JSON object out of a model reply, fences and chatter allowed."""
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return {}
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


class Verifier:
    def __init__(self, repo: Path, complete=None, *, ledger: Path | None = None,
                 base: str = "main"):
        self.repo = Path(repo)
        self.complete = complete
        self.ledger = ledger
        self.base = base

    def review(self, handoff: Handoff, ticket: Ticket | None = None) -> Review:
        evidence = load_evidence(handoff.gate)
        stage = handoff.stage

        # 1. Is the claim even checkable?
        code, sha = _git(self.repo, "rev-parse", "--verify", f"{handoff.commit}^{{commit}}")
        if code != 0 or not sha:
            return self._finish(stage, Outcome.FAIL,
                                ["commit could not be found in the repository"],
                                [Finding(Severity.BLOCKER,
                                         f"commit {handoff.commit} is not in this repository")],
                                evidence, "")
        diff = diff_summary(self.repo, sha, base=self.base)
        clean = evidence.get("clean_checkout")
        gate_line = (
            f"`{evidence.get('command', '?')}` exited {evidence.get('exit_code', '?')} "
            f"on the worktree and {evidence.get('clean_exit_code', '?')} on a clean checkout"
        )
        clean_field = f"yes — {gate_line}" if evidence else "not performed: no evidence file"

        # 2. Deterministic: red gate, missing evidence, empty diff.
        blockers: list[Finding] = []
        if not evidence:
            blockers.append(Finding(Severity.BLOCKER,
                                    f"no gatekeeper evidence at {handoff.gate}"))
        elif not (evidence.get("passed") and evidence.get("clean_passed")):
            blockers.append(Finding(Severity.BLOCKER, f"gate red: {gate_line}"))
        if diff == "(empty diff)":
            blockers.append(Finding(Severity.BLOCKER, "the commit changes nothing"))
        for gap in handoff.gaps:
            if "gate FAILED" in gap:
                blockers.append(Finding(Severity.BLOCKER, gap))

        if blockers:
            return self._finish(
                stage, Outcome.FAIL,
                [f"gate: {gate_line}" if evidence else "gate: no evidence",
                 f"commit {handoff.commit} exists; diff is {len(diff)} chars"],
                blockers, evidence, clean_field,
            )

        # 3. Judgement: the model reviews the diff, the rules keep it honest.
        findings: list[Finding] = []
        criteria = [f"gate green: {gate_line}"]
        if self.complete is not None:
            prompt = REVIEW_PROMPT.format(
                goal=ticket.goal if ticket else "(ticket not supplied)",
                acceptance=ticket.acceptance_test if ticket else evidence.get("expected", "?"),
                gate=json.dumps(evidence, indent=2)[:1500],
                diff=diff[:6000],
            )
            data = _json_object(self.complete(prompt))
            criteria += [str(c) for c in data.get("criteria", [])][:8]
            findings += [Finding(Severity.BLOCKER, str(b)) for b in data.get("blockers", [])]
            findings += [Finding(Severity.RISK, str(r)) for r in data.get("risks", [])]
            findings += [Finding(Severity.NIT, str(n)) for n in data.get("nits", [])]

        outcome = Outcome.FAIL if any(
            f.severity is Severity.BLOCKER for f in findings
        ) else Outcome.PASS
        return self._finish(stage, outcome, criteria, findings, evidence, clean_field)

    def _finish(self, stage: str, outcome: Outcome, criteria: list[str],
                findings: list[Finding], evidence: dict, clean: str) -> Review:
        verdict = Verdict(
            stage=stage,
            outcome=outcome,
            criteria=criteria or ["reviewed"],
            findings=findings,
            clean_checkout=clean,
            next_step=(
                "merge and dispatch the next stage" if outcome is Outcome.PASS
                else "Builder repairs with a new attempt"
            ),
        )
        record(self.ledger, "verifier", "verdict", stage, outcome=outcome.value,
               findings=[f.render() for f in findings][:6])
        return Review(verdict=verdict, evidence=evidence, diff="")
