"""The room message contract: TICKET, HANDOFF, VERDICT, STATE.

Every message in the room has exactly one owner, and the recipient sees only
the messages that mention it. So each message must carry everything the
recipient needs: acceptance criteria, the commands that were run, the evidence
path, and an honest list of gaps. This module is the single place where those
four formats are written and read, so a seat never invents its own dialect.

Render -> send through `band_send_message`. Parse -> act on what was said.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum

# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------

_MENTION = re.compile(r"(?:@[\w.-]+(?:/[\w.-]+)?\s*)+")


def strip_mentions(text: str) -> str:
    """Drop leading @mentions; a seat must never echo its own address back."""
    return _MENTION.sub("", text, count=1).strip()


_MENTION_ANY = re.compile(r"@[\w.-]+(?:/[\w.-]+)?")


def clean(text: str) -> str:
    """Remove every @mention token, wherever BAND put the chips.

    The platform prepends the mentioned participants to the message body, so a
    message that starts with `@Jarif Ur Rahim @Builder` would otherwise push
    `TICKET` off the start of its line and break the contract.
    """
    text = _MENTION_ANY.sub(" ", text)
    return "\n".join(line.strip() for line in text.splitlines())


def _lines(body: str) -> list[str]:
    return [ln.rstrip() for ln in body.strip().splitlines() if ln.strip()]


def _field(body: str, label: str) -> str | None:
    """Return the text after 'Label:' (single line), or None."""
    pattern = re.compile(rf"^{re.escape(label)}\s*:\s*(.*)$", re.IGNORECASE)
    for line in _lines(body):
        m = pattern.match(line)
        if m:
            return m.group(1).strip()
    return None


def _block(body: str, label: str) -> list[str]:
    """Return the indented/numbered lines that follow 'Label:'."""
    collected: list[str] = []
    capturing = False
    for line in _lines(body):
        if re.match(rf"^{re.escape(label)}\s*:", line, re.IGNORECASE):
            capturing = True
            tail = line.split(":", 1)[1].strip()
            if tail:
                collected.append(tail)
            continue
        if capturing:
            if re.match(r"^[A-Z][\w /()-]*:", line):  # next label starts
                break
            collected.append(line.strip())
    return collected


class Kind(StrEnum):
    TICKET = "TICKET"
    HANDOFF = "HANDOFF"
    VERDICT = "VERDICT"
    STATE = "STATE"


class Outcome(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"


class Severity(StrEnum):
    BLOCKER = "BLOCKER"
    RISK = "RISK"
    NIT = "NIT"


class ProtocolError(ValueError):
    """A message that does not satisfy the contract."""


# --------------------------------------------------------------------------
# TICKET — Conductor -> Builder
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Ticket:
    stage: str
    attempt: int
    goal: str
    acceptance_test: str
    branch: str
    files_in_scope: str
    evidence_required: str = "commit hash, gatekeeper JSON, list of commands run"
    budget: str = "25 min, 120k tokens"
    do_not: str = "touch other stages' files, change the test to make it pass"
    reply_to: str = "@verifier with HANDOFF, then @conductor with STATUS"

    def validate(self) -> list[str]:
        problems: list[str] = []
        if not self.stage:
            problems.append("stage id is empty")
        if self.attempt < 1:
            problems.append("attempt must be >= 1")
        if not self.goal:
            problems.append("goal is empty")
        if not self.acceptance_test:
            problems.append("acceptance_test is empty (an exact command + expected result)")
        if not self.branch:
            problems.append("branch is empty")
        if not self.files_in_scope:
            problems.append("files_in_scope is empty (directories only)")
        return problems

    def render(self, mention: str = "@builder") -> str:
        return "\n".join(
            [
                f"{mention} TICKET {self.stage} / attempt {self.attempt}",
                f"Goal: {self.goal}",
                f"Acceptance test: {self.acceptance_test}",
                f"Branch/worktree: {self.branch}",
                f"Files in scope: {self.files_in_scope}",
                f"Evidence required: {self.evidence_required}",
                f"Budget: {self.budget}",
                f"Do not: {self.do_not}",
                f"Reply to {self.reply_to}.",
            ]
        )

    @classmethod
    def parse(cls, text: str) -> "Ticket":
        body = clean(text)
        m = re.search(rf"^{Kind.TICKET}\s+(\S+)\s*/\s*attempt\s+(\d+)", body, re.MULTILINE)
        if not m:
            raise ProtocolError("not a TICKET: expected 'TICKET <stage> / attempt <n>'")
        ticket = cls(
            stage=m.group(1),
            attempt=int(m.group(2)),
            goal=_field(body, "Goal") or "",
            acceptance_test=_field(body, "Acceptance test") or "",
            branch=_field(body, "Branch/worktree") or "",
            files_in_scope=_field(body, "Files in scope") or "",
            evidence_required=_field(body, "Evidence required") or cls.evidence_required,
            budget=_field(body, "Budget") or cls.budget,
            do_not=_field(body, "Do not") or cls.do_not,
        )
        problems = ticket.validate()
        if problems:
            raise ProtocolError("; ".join(problems))
        return ticket


# --------------------------------------------------------------------------
# HANDOFF — Builder -> Verifier
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Handoff:
    stage: str
    commit: str
    changed: list[str]
    commands: list[str]
    gate: str
    gaps: list[str] = field(default_factory=list)

    def validate(self) -> list[str]:
        problems: list[str] = []
        if not self.stage:
            problems.append("stage id is empty")
        if not re.fullmatch(r"[0-9a-f]{7,40}", self.commit or ""):
            problems.append("commit must be a hex sha (7-40 chars)")
        if not self.changed:
            problems.append("'What changed' needs at least one line")
        if not self.commands:
            problems.append("'Commands run and results' needs pasted output, not a summary")
        if not self.gate:
            problems.append("gatekeeper JSON path is missing")
        return problems

    def render(self, mention: str = "@verifier") -> str:
        gaps = self.gaps or ["none"]
        return "\n".join(
            [
                f"{mention} HANDOFF {self.stage}",
                f"Commit: {self.commit} on stage/{self.stage.lower()}",
                "What changed:",
                *[f"  - {c}" for c in self.changed],
                "Commands run and results:",
                *[f"  {c}" for c in self.commands],
                f"Gate: {self.gate}",
                f"Known gaps / deviations: {', '.join(gaps)}",
            ]
        )

    @classmethod
    def parse(cls, text: str) -> "Handoff":
        body = clean(text)
        m = re.search(rf"^{Kind.HANDOFF}\s+(\S+)", body, re.MULTILINE)
        if not m:
            raise ProtocolError("not a HANDOFF: expected 'HANDOFF <stage>'")
        commit_line = _field(body, "Commit") or ""
        handoff = cls(
            stage=m.group(1),
            commit=commit_line.split()[0] if commit_line else "",
            changed=[c.lstrip("- ").strip() for c in _block(body, "What changed")],
            commands=_block(body, "Commands run and results"),
            gate=_field(body, "Gate") or "",
            gaps=[
                g.strip()
                for g in (_field(body, "Known gaps / deviations") or "none").split(",")
                if g.strip() and g.strip().lower() != "none"
            ],
        )
        problems = handoff.validate()
        if problems:
            raise ProtocolError("; ".join(problems))
        return handoff


# --------------------------------------------------------------------------
# VERDICT — Verifier -> Conductor (cc Builder on FAIL)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Finding:
    severity: Severity
    text: str

    def render(self) -> str:
        return f"[{self.severity}] {self.text}"

    @classmethod
    def parse(cls, line: str) -> "Finding":
        m = re.match(r"^\[(BLOCKER|RISK|NIT)\]\s*(.+)$", line.strip(), re.IGNORECASE)
        if not m:
            raise ProtocolError(f"finding must start with [BLOCKER], [RISK] or [NIT]: {line!r}")
        return cls(Severity(m.group(1).upper()), m.group(2).strip())


@dataclass(frozen=True)
class Verdict:
    stage: str
    outcome: Outcome
    criteria: list[str]
    findings: list[Finding] = field(default_factory=list)
    clean_checkout: str = ""
    next_step: str = ""

    def validate(self) -> list[str]:
        problems: list[str] = []
        if not self.stage:
            problems.append("stage id is empty")
        if not self.criteria:
            problems.append("criteria check needs at least one line")
        if not self.clean_checkout:
            problems.append("'Re-run performed on clean checkout' is missing")
        if self.outcome is Outcome.FAIL and not any(
            f.severity is Severity.BLOCKER for f in self.findings
        ):
            problems.append("a FAIL needs at least one [BLOCKER] finding")
        if self.outcome is Outcome.PASS and any(
            f.severity is Severity.BLOCKER for f in self.findings
        ):
            problems.append("a PASS cannot carry [BLOCKER] findings")
        return problems

    def render(self, mention: str = "@conductor") -> str:
        lines = [
            f"{mention} VERDICT {self.stage}: {self.outcome}",
            "Criteria check:",
            *[f"  - {c}" for c in self.criteria],
            "Findings:" if self.findings else "Findings: none",
            *[f"  {i}. {f.render()}" for i, f in enumerate(self.findings, 1)],
            f"Re-run performed on clean checkout: {self.clean_checkout}",
        ]
        if self.next_step:
            lines.append(f"Next: {self.next_step}")
        return "\n".join(lines)

    @classmethod
    def parse(cls, text: str) -> "Verdict":
        body = clean(text)
        m = re.search(
            rf"^{Kind.VERDICT}\s+(\S+)\s*:\s*(PASS|FAIL)", body, re.MULTILINE | re.IGNORECASE
        )
        if not m:
            raise ProtocolError("not a VERDICT: expected 'VERDICT <stage>: PASS|FAIL'")
        findings: list[Finding] = []
        for line in _block(body, "Findings"):
            line = re.sub(r"^\d+\.\s*", "", line)
            if line.lower() == "none":
                continue
            findings.append(Finding.parse(line))
        verdict = cls(
            stage=m.group(1),
            outcome=Outcome(m.group(2).upper()),
            criteria=[c.lstrip("- ").strip() for c in _block(body, "Criteria check")],
            findings=findings,
            clean_checkout=_field(body, "Re-run performed on clean checkout") or "",
            next_step=_field(body, "Next") or "",
        )
        problems = verdict.validate()
        if problems:
            raise ProtocolError("; ".join(problems))
        return verdict


# --------------------------------------------------------------------------
# STATE — Scribe -> Conductor, after every stage
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class StateUpdate:
    after_stage: str
    passed: list[str]
    open_risks: list[str]
    next_step: str
    budget_used: str

    def render(self, mention: str = "@conductor") -> str:
        return "\n".join(
            [
                f"{mention} STATE after {self.after_stage}",
                f"Passed: {', '.join(self.passed) if self.passed else 'none'}",
                f"Open risks: {', '.join(self.open_risks) if self.open_risks else 'none'}",
                f"Next: {self.next_step}",
                f"Budget used: {self.budget_used}",
            ]
        )

    @classmethod
    def parse(cls, text: str) -> "StateUpdate":
        body = clean(text)
        m = re.search(rf"^{Kind.STATE}\s+after\s+(\S+)", body, re.MULTILINE)
        if not m:
            raise ProtocolError("not a STATE: expected 'STATE after <stage>'")
        return cls(
            after_stage=m.group(1),
            passed=[
                s.strip()
                for s in (_field(body, "Passed") or "").split(",")
                if s.strip() and s.strip().lower() != "none"
            ],
            open_risks=[
                s.strip()
                for s in (_field(body, "Open risks") or "").split(",")
                if s.strip() and s.strip().lower() != "none"
            ],
            next_step=_field(body, "Next") or "",
            budget_used=_field(body, "Budget used") or "",
        )


Message = Ticket | Handoff | Verdict | StateUpdate


def parse_any(text: str) -> Message:
    """Parse whichever contract the message is, by its first keyword."""
    body = clean(text)
    if re.search(rf"^{Kind.TICKET}\b", body, re.MULTILINE):
        return Ticket.parse(body)
    if re.search(rf"^{Kind.HANDOFF}\b", body, re.MULTILINE):
        return Handoff.parse(body)
    if re.search(rf"^{Kind.VERDICT}\b", body, re.MULTILINE):
        return Verdict.parse(body)
    if re.search(rf"^{Kind.STATE}\b", body, re.MULTILINE):
        return StateUpdate.parse(body)
    raise ProtocolError("message matches none of TICKET, HANDOFF, VERDICT, STATE")
