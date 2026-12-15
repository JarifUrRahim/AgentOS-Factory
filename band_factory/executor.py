"""The Executor: the part of the Builder that actually touches files.

A Builder seat is an LLM plus this loop. The model is not given a shell and a
wish; it is given four tools and one worktree, and every action it takes is a
JSON object that this module parses, checks and executes:

    {"tool": "list",  "path": "app"}
    {"tool": "read",  "path": "app/health.py"}
    {"tool": "write", "path": "app/health.py", "content": "..."}
    {"tool": "run",   "command": "pytest tests/test_health.py -q"}
    {"tool": "done",  "summary": "added /health, two tests pass"}

Why a JSON protocol instead of native tool calls: the same loop then works with
any chat model (Cohere, an OpenAI-compatible proxy, a local vLLM) and every step
is logged verbatim, which is what the ledger and the judges see.

The loop is deliberately paranoid:

* every path is resolved and must stay inside the worktree — `../../etc/passwd`
  is refused, not sanitised;
* `git push`, `git checkout`, `rm -rf /`, `sudo`, network fetches are refused;
  the Builder commits through `worktrees.commit_all`, not through the model;
* a step that does nothing new twice in a row ends the run instead of burning
  the budget;
* the run always ends with an `ExecResult`, never an exception, because the
  Conductor needs a ticket answered even when the Builder failed.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from band_factory.protocol import Ticket

SYSTEM = """You are the Builder seat of a dark software factory. You work inside ONE git
worktree and ONE ticket. You cannot see anything outside the worktree.

Tools (reply with exactly one JSON object, nothing else):
  {"tool": "list",  "path": "<dir>"}                     list a directory
  {"tool": "read",  "path": "<file>"}                     read a file
  {"tool": "write", "path": "<file>", "content": "<text>"} write a whole file
  {"tool": "run",   "command": "<shell>"}                 run a command in the worktree
  {"tool": "done",  "summary": "<one line>"}              finish: the work is committed next

Rules:
- BEFORE writing anything, read every test file that covers your scope: the tests name the
  exact functions, classes and constants you must provide.
- Standard library only. Never install packages.
- Smallest change that makes the acceptance test pass, plus the test itself. Keep each
  file short: a complete reply is one JSON object of at most 4000 tokens.
- Never weaken, skip or delete a test to get green.
- Stay inside the files in scope unless a new file is required for the ticket.
- Never write status, handoff, notes, report or README files: your report is the summary
  line, not a file. Only source code and tests belong in the commit.
- Run the acceptance command before you say done. Paste nothing, just run it.
- If you are blocked, say done with a summary that starts with "BLOCKED:" and why.
"""

REFUSED = (
    "git push",
    "git checkout",
    "git reset",
    "git rebase",
    "sudo",
    "rm -rf /",
    "curl ",
    "wget ",
    "ssh ",
    "pip install",
    "uv add",
)


class ExecError(RuntimeError):
    """The loop cannot continue (bad action, escaping path, exhausted budget)."""


@dataclass
class Action:
    tool: str
    args: dict

    @classmethod
    def parse(cls, text: str) -> "Action":
        """Find the last JSON object in a model reply that carries a `tool`.

        Models answer in three shapes: the bare object, a fenced ```json block,
        or prose wrapped around an object. A nested object (a `write` whose
        content happens to contain braces) breaks a naive non-greedy regex, so
        the fallback decodes from every `{` with `raw_decode` and keeps the last
        object that parses and names a tool.
        """
        fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
        candidates = fenced + re.findall(r"\{.*?\}", text, re.DOTALL)
        found: dict | None = None
        for chunk in candidates:
            try:
                data = json.loads(chunk)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict) and "tool" in data:
                found = data
        if found is None:
            decoder = json.JSONDecoder()
            for i, ch in enumerate(text):
                if ch != "{":
                    continue
                try:
                    data, _ = decoder.raw_decode(text[i:])
                except json.JSONDecodeError:
                    continue
                if isinstance(data, dict) and "tool" in data:
                    found = data
        if found is None:
            raise ExecError("no JSON action in the reply")
        return cls(str(found["tool"]).lower(), {k: v for k, v in found.items() if k != "tool"})


@dataclass
class Step:
    n: int
    tool: str
    args: dict
    observation: str


@dataclass
class ExecResult:
    ticket: str
    done: bool
    summary: str
    steps: list[Step] = field(default_factory=list)
    blocked: bool = False

    @property
    def commands(self) -> list[str]:
        return [s.args.get("command", "") for s in self.steps if s.tool == "run"]

    @property
    def files_written(self) -> list[str]:
        return [s.args.get("path", "") for s in self.steps if s.tool == "write"]

    def transcript(self, limit: int = 12) -> list[str]:
        return [f"[{s.n}] {s.tool} {s.args.get('path') or s.args.get('command', '')} -> "
                f"{s.observation.splitlines()[0][:120] if s.observation else ''}"
                for s in self.steps[-limit:]]


def _safe_path(root: Path, raw: str) -> Path:
    if not raw or raw.startswith("/") or raw.startswith("~"):
        raise ExecError(f"path must be relative to the worktree: {raw!r}")
    target = (root / raw).resolve()
    if root.resolve() not in target.parents and target != root.resolve():
        raise ExecError(f"path escapes the worktree: {raw!r}")
    return target


@dataclass
class Executor:
    worktree: Path
    complete: Callable[[str], str]
    max_steps: int = 24
    command_timeout_s: int = 300
    max_output_chars: int = 3000

    def run(self, ticket: Ticket) -> ExecResult:
        transcript: list[str] = []
        steps: list[Step] = []
        last_signature: str | None = None
        repeats = 0
        parse_failures = 0
        self._shrink_warned: set[str] = set()

        for n in range(1, self.max_steps + 1):
            prompt = self._prompt(ticket, transcript)
            try:
                reply = self.complete(prompt)
            except Exception as exc:  # unreachable server, token limit, provider error
                parse_failures += 1
                if parse_failures > 2:
                    return ExecResult(ticket.stage, False, f"BLOCKED: model backend failed: {exc}",
                                      steps, blocked=True)
                transcript.append(f"[{n}] model: {str(exc)[:200]}. No reply was executed.")
                steps.append(Step(n, "model", {}, transcript[-1]))
                continue
            try:
                action = Action.parse(reply)
            except ExecError as exc:
                parse_failures += 1
                if parse_failures > 2:  # three chances, then the ticket is honestly blocked
                    return ExecResult(ticket.stage, False, f"BLOCKED: {exc}", steps, blocked=True)
                transcript.append(
                    f"[{n}] parser: {exc}. Nothing was executed. Reply with EXACTLY one "
                    'JSON object such as {"tool": "read", "path": "app/store.py"} and no prose.'
                )
                steps.append(Step(n, "parse", {}, transcript[-1]))
                continue
            parse_failures = 0

            signature = json.dumps([action.tool, action.args], sort_keys=True)
            repeats = repeats + 1 if signature == last_signature else 0
            last_signature = signature
            if repeats >= 2:
                return ExecResult(
                    ticket.stage, False, "BLOCKED: the model repeated the same action twice",
                    steps, blocked=True,
                )
            if repeats == 1 and action.tool == "write":
                # An identical file rewrite after a failure changes nothing. One nudge,
                # with the failing output in front of it; a second repeat is a block.
                transcript.append(
                    f"[{n}] note: you are writing the same file content again, so nothing "
                    "changes. Read the failing test output above, find the exact assertion "
                    "that fails, and change the code so it passes."
                )
                steps.append(Step(n, "note", {}, transcript[-1]))
                continue

            if action.tool == "done":
                summary = str(action.args.get("summary", "")).strip() or "done"
                if summary.upper().startswith("BLOCKED") and not steps:
                    # A model that declares itself blocked before doing anything
                    # is guessing. Give it one look at the repository first.
                    parse_failures += 1
                    if parse_failures <= 1:
                        transcript.append(
                            f"[{n}] note: you have executed nothing yet, so you cannot be "
                            "blocked. Start with {\"tool\": \"list\", \"path\": \".\"} or read "
                            "the acceptance test, then act."
                        )
                        steps.append(Step(n, "note", {}, transcript[-1]))
                        continue
                return ExecResult(
                    ticket.stage, True, summary, steps, blocked=summary.upper().startswith("BLOCKED")
                )

            try:
                observation = self._execute(action)
            except ExecError as exc:
                observation = f"REFUSED: {exc}"
            step = Step(n, action.tool, action.args, observation)
            steps.append(step)
            transcript.append(f"[{n}] {action.tool} {action.args}\n-> {observation}")

        return ExecResult(
            ticket.stage, False, f"BLOCKED: budget of {self.max_steps} steps exhausted",
            steps, blocked=True,
        )

    # -- tools -----------------------------------------------------------
    def _execute(self, action: Action) -> str:
        if action.tool == "list":
            path = _safe_path(self.worktree, str(action.args.get("path", ".")))
            if not path.is_dir():
                return f"not a directory: {path.name}"
            entries = sorted(p.name + ("/" if p.is_dir() else "") for p in path.iterdir()
                             if p.name not in (".git", "__pycache__", ".venv"))
            return "\n".join(entries[:80]) or "(empty)"

        if action.tool == "read":
            path = _safe_path(self.worktree, str(action.args.get("path", "")))
            if not path.is_file():
                return f"no such file: {path.name}"
            return path.read_text(encoding="utf-8", errors="replace")[: self.max_output_chars]

        if action.tool == "write":
            path = _safe_path(self.worktree, str(action.args.get("path", "")))
            content = str(action.args.get("content", ""))
            # A small model's stub can clobber code an earlier stage merged. Refuse a
            # rewrite that loses most of an existing file, once; a repeat is accepted.
            if path.is_file():
                old = path.read_text(encoding="utf-8", errors="replace")
                key = str(path.relative_to(self.worktree))
                if len(old) >= 200 and len(content) < len(old) / 2 and key not in self._shrink_warned:
                    self._shrink_warned.add(key)
                    return (f"NOT WRITTEN: this would replace a {len(old)}-char file with "
                            f"{len(content)} chars. Earlier stages may depend on it. Read it "
                            "first, keep its behaviour, and repeat the write only if you are sure.")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            return f"wrote {len(content)} chars to {path.relative_to(self.worktree)}"

        if action.tool == "run":
            command = str(action.args.get("command", "")).strip()
            if not command:
                raise ExecError("empty command")
            low = command.lower()
            for bad in REFUSED:
                if bad in low:
                    raise ExecError(f"command not allowed for a Builder: {bad.strip()!r}")
            proc = subprocess.run(
                command, shell=True, cwd=self.worktree, capture_output=True, text=True,
                timeout=self.command_timeout_s,
            )
            output = ((proc.stdout or "") + (proc.stderr or "")).strip()
            return f"exit {proc.returncode}\n{output[-self.max_output_chars:]}"

        raise ExecError(f"unknown tool {action.tool!r}")

    # -- prompt ----------------------------------------------------------
    def _prompt(self, ticket: Ticket, transcript: list[str]) -> str:
        tree = self._tree()
        history = "\n\n".join(transcript[-10:]) or "(nothing yet)"
        has_read = any(
            step.startswith("[") and "] read " in step.splitlines()[0] for step in transcript
        )
        nudge = "" if has_read else (
            "\nYou have not read any file yet. Read the test files first.\n"
        )
        return (
            f"{SYSTEM}\n\n"
            f"TICKET {ticket.stage} / attempt {ticket.attempt}\n"
            f"Goal: {ticket.goal}\n"
            f"Acceptance test: {ticket.acceptance_test}\n"
            f"Files in scope: {ticket.files_in_scope}\n"
            f"Do not: {ticket.do_not}\n\n"
            f"Worktree contents:\n{tree}\n\n"
            f"What you have done so far:\n{history}\n\n"
            f"{nudge}"
            "Reply with exactly one JSON action."
        )

    def _tree(self, limit: int = 60) -> str:
        rows: list[str] = []
        for path in sorted(self.worktree.rglob("*")):
            rel = path.relative_to(self.worktree)
            if any(part in (".git", "__pycache__", ".venv", "node_modules") for part in rel.parts):
                continue
            rows.append(str(rel) + ("/" if path.is_dir() else ""))
            if len(rows) >= limit:
                rows.append("...")
                break
        return "\n".join(rows) or "(empty repository)"
