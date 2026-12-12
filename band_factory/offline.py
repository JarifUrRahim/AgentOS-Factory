"""Offline mode: the factory floor with the model unplugged.

Judges run this in a container with no outbound network, so nothing here may
touch a socket. The only thing a model really contributes to a stage is the
file set the Builder writes; this module replaces the model with a *recorded*
file set — the exact files a live Builder produced for that stage — and replays
them through the same Executor, the same worktree, the same Gatekeeper and the
same merge path. Nothing about the pipeline is faked:

* the Builder still gets JSON tool calls, one per step, and the Executor still
  validates every path and runs the acceptance command;
* the Gatekeeper still runs the test twice (worktree + clean checkout);
* the Verifier still reviews the real diff — with `complete=None` it uses its
  deterministic rules only, which is the layer that can never be talked out of
  a red gate;
* the Conductor still merges with `git merge --no-ff` after a PASS.

What is recorded, and what that means: the file sets under
`examples/linkvault/stages/` were captured from the live run of 12 December
2026 (commits 9eebae3, 54c049e, f03dcef). The recording is the model's output,
not the factory's logic. Swap `--stages` for a directory of your own recorded
stages and the same offline floor runs them.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

ACCEPTANCE = re.compile(r"Acceptance(?: test)?:\s*(.+?)\s*->", re.DOTALL)
STAGE = re.compile(r"\b(S\d+)\b")


class RecordedFiles:
    """One directory per stage holding `files.json` ({path: full content})."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        if not self.root.is_dir():
            raise FileNotFoundError(f"no recorded stages at {self.root}")

    def stages(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if (p / "files.json").is_file())

    def files(self, stage: str) -> dict[str, str]:
        path = self.root / stage / "files.json"
        if not path.is_file():
            raise KeyError(f"stage {stage} has no recorded file set at {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"{path} must hold an object of path -> content")
        return {str(k): str(v) for k, v in data.items()}

    def acceptance(self, stage: str) -> str | None:
        """What the recording was asked to satisfy — the licence to replay it."""
        path = self.root / stage / "recorded.json"
        if not path.is_file():
            return None
        return str(json.loads(path.read_text(encoding="utf-8")).get("acceptance", ""))

    def explains(self, stage: str, acceptance: str) -> bool:
        """True only when this recording is the answer to *this* stage."""
        recorded = self.acceptance(stage)
        return recorded is not None and recorded.strip() == acceptance.strip()


class RecordedCompleter:
    """A `complete(prompt) -> str` callable that replays a recorded stage.

    The Executor asks one JSON tool call at a time; the recording answers:
    write every recorded file, run the acceptance command, then say done. Each
    prompt is matched to a stage by its ticket text, so a re-planned or
    retried stage replays from the top instead of drifting.
    """

    def __init__(self, recorded: RecordedFiles):
        self.recorded = recorded
        self._cursor: dict[str, int] = defaultdict(int)

    def _script(self, prompt: str) -> list[str]:
        match = STAGE.search(prompt)
        stage = match.group(1) if match else self.recorded.stages()[0]
        acc = ACCEPTANCE.search(prompt)
        command = acc.group(1).strip() if acc else "python3 -m pytest -q"
        steps = [
            json.dumps({"tool": "write", "path": path, "content": content})
            for path, content in self.recorded.files(stage).items()
        ]
        steps.append(json.dumps({"tool": "run", "command": command}))
        steps.append(json.dumps({"tool": "done",
                                 "summary": f"{stage} replayed from the recorded file set"}))
        return steps

    def __call__(self, prompt: str) -> str:
        match = STAGE.search(prompt)
        stage = match.group(1) if match else self.recorded.stages()[0]
        script = self._script(prompt)
        i = self._cursor[stage]
        self._cursor[stage] = i + 1
        return script[min(i, len(script) - 1)]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)


def prepare_repo(template: str | Path, dest: str | Path) -> Path:
    """Copy a tests-first template and make it a real repository with one commit."""
    template, dest = Path(template), Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(template, dest)
    _git(dest, "init", "-q", "-b", "main")
    _git(dest, "config", "user.email", "factory@localhost")
    _git(dest, "config", "user.name", "AgentOS Factory")
    _git(dest, "add", "-A")
    _git(dest, "commit", "-q", "-m", "tests first: the factory implements this")
    return dest
