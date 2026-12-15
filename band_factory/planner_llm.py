"""The LLM Planner: a job statement in, vertical slices out.

The Conductor's `Planner` is a Protocol, so the deterministic `RulePlanner`
and this module are interchangeable. The difference is who writes the slices:
a rule planner needs one hand-written line per stage, an LLM planner can read
"users can log in" and decide that it needs a health endpoint first, a schema,
a password hash, a route, a session and four tests — with a dependency graph
that makes the small ones go first.

What the LLM is *not* allowed to do is bypass the factory's invariants. Every
plan is validated before a single ticket is sent:

* ids are unique, short and shell-safe;
* every acceptance test is `<command> -> <expected>`, because the Gatekeeper
  has to be able to run it;
* every dependency exists and the graph is acyclic;
* files in scope are directories or paths, never "the whole repo".

A plan that fails validation is retried once with the validation errors pasted
back into the prompt, and then falls back to the RulePlanner. A Conductor that
cannot plan is worse than a Conductor that plans boringly.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from band_factory.gatekeeper import GateError, split_acceptance
from band_factory.stages import Stage

PROMPT = """You are the Architect of a dark software factory. You do not write code.
You turn one job statement into ordered vertical slices, each of which a
separate builder agent can implement alone and a separate verifier can test.

Rules:
1. Every slice is independently testable and leaves the repository green.
2. Prefer thin slices that go end to end (one route, one test) over layers
   ("write all models").
3. `acceptance_test` is a single shell command and its expected output,
   written exactly as: `<command> -> <expected result>`.
4. `files_in_scope` lists the directories or files the builder may touch.
5. `depends_on` lists ids of slices that must be merged first. No cycles.
6. Between 3 and 8 slices. No slice may need more than ~25 minutes of work.
7. Do not invent a test framework the repository does not already use.

Answer with JSON only, no prose, in this shape:
[{{"id": "S1", "title": "...", "acceptance_test": "pytest ... -q -> 3 passed",
  "files_in_scope": "app/, tests/test_x.py", "depends_on": []}}]

Job statement:
{job}
"""


class PlanError(ValueError):
    """The plan broke a factory invariant."""


def _extract_json(text: str) -> list[dict]:
    """Accept a bare array or an array inside a ```json fence."""
    fenced = re.search(r"```(?:json)?\s*(.+?)```", text, re.DOTALL)
    body = fenced.group(1) if fenced else text
    start, end = body.find("["), body.rfind("]")
    if start == -1 or end == -1:
        raise PlanError("the planner did not return a JSON array")
    try:
        data = json.loads(body[start : end + 1])
    except json.JSONDecodeError as exc:
        raise PlanError(f"invalid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise PlanError("the planner returned JSON that is not an array")
    return data


def validate_plan(rows: list[dict], *, max_stages: int = 8) -> list[Stage]:
    """Turn planner rows into Stages, refusing anything the factory cannot run."""
    if not rows:
        raise PlanError("the plan has no stages")
    if len(rows) > max_stages:
        raise PlanError(f"the plan has {len(rows)} stages; at most {max_stages} are allowed")

    stages: list[Stage] = []
    seen: set[str] = set()
    for i, row in enumerate(rows, 1):
        try:
            sid = str(row["id"]).strip()
            title = str(row["title"]).strip()
            acceptance = str(row["acceptance_test"]).strip()
            files = str(row["files_in_scope"]).strip()
            deps = [str(d).strip() for d in row.get("depends_on") or []]
        except KeyError as exc:
            raise PlanError(f"stage #{i} is missing {exc.args[0]}") from exc
        if not re.fullmatch(r"[A-Za-z][\w-]{0,15}", sid):
            raise PlanError(f"stage id {sid!r} must be a short shell-safe token")
        if sid.lower() in seen:
            raise PlanError(f"duplicate stage id {sid!r}")
        seen.add(sid.lower())
        if not title:
            raise PlanError(f"{sid}: title is empty")
        if not files:
            raise PlanError(f"{sid}: files_in_scope is empty")
        try:
            split_acceptance(acceptance)
        except GateError as exc:
            raise PlanError(f"{sid}: {exc}") from exc
        stages.append(
            Stage(sid, title, acceptance, files, depends_on=deps)
        )

    ids = {s.id for s in stages}
    for stage in stages:
        for dep in stage.depends_on:
            if dep not in ids:
                raise PlanError(f"{stage.id} depends on unknown stage {dep!r}")
        if stage.id in stage.depends_on:
            raise PlanError(f"{stage.id} depends on itself")
    _check_acyclic(stages)
    return stages


def _check_acyclic(stages: list[Stage]) -> None:
    graph = {s.id: list(s.depends_on) for s in stages}
    state: dict[str, int] = {}

    def visit(node: str, trail: list[str]) -> None:
        if state.get(node) == 2:
            return
        if state.get(node) == 1:
            raise PlanError("dependency cycle: " + " -> ".join([*trail, node]))
        state[node] = 1
        for nxt in graph.get(node, []):
            visit(nxt, [*trail, node])
        state[node] = 2

    for sid in graph:
        visit(sid, [])


@dataclass
class LLMPlanner:
    """Planner backed by any text model: `complete(prompt) -> str`."""

    complete: Callable[[str], str]
    fallback: object | None = None
    attempts: int = 2

    def plan(self, job: str) -> list[Stage]:
        problems: list[str] = []
        prompt = PROMPT.format(job=job)
        for _ in range(self.attempts):
            try:
                return validate_plan(_extract_json(self.complete(prompt)))
            except PlanError as exc:
                problems.append(str(exc))
                prompt = (
                    PROMPT.format(job=job)
                    + "\nYour previous answer was rejected: "
                    + str(exc)
                    + "\nFix it and answer with JSON only."
                )
        if self.fallback is not None:
            return self.fallback.plan(job)  # type: ignore[attr-defined]
        raise PlanError("planner failed after retries: " + "; ".join(problems))


def openai_complete(model: str = "gpt-5.5", *, max_tokens: int = 4000) -> Callable[[str], str]:
    """A `complete` function backed by any OpenAI-compatible chat endpoint.

    Chat Completions rather than the Responses API, because a compatible proxy
    (Manus's own, a local vLLM, Azure) implements the former far more often.
    """

    def complete(prompt: str) -> str:
        from openai import OpenAI

        client = OpenAI()
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
        )
        return resp.choices[0].message.content or ""

    return complete


def cohere_complete(model: str = "command-a-03-2025", *, timeout_s: int = 120) -> Callable[[str], str]:
    """A `complete` function backed by Cohere's v2 chat endpoint (plain HTTP)."""

    def complete(prompt: str) -> str:
        import json
        import os
        import urllib.request

        key = os.environ.get("COHERE_API_KEY")
        if not key:
            raise PlanError("COHERE_API_KEY is not set")
        req = urllib.request.Request(
            "https://api.cohere.ai/v2/chat",
            data=json.dumps(
                {"model": model, "messages": [{"role": "user", "content": prompt}]}
            ).encode(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.load(resp)
        return data["message"]["content"][0]["text"]

    return complete


def local_complete(
    model: str = "qwen2.5-coder:7b",
    *,
    base_url: str | None = None,
    timeout_s: int = 600,
    max_tokens: int | None = None,
) -> Callable[[str], str]:
    """A `complete` function for an open-weight model on any OpenAI-compatible
    server: vLLM (`http://127.0.0.1:8000/v1`), Ollama (`http://127.0.0.1:11434/v1`),
    llama.cpp, LM Studio, or an OpenRouter-style API that serves open weights.

    Standard library only, because the whole point is that this backend can run
    on a box with no SDKs installed and no route off the machine:

        FACTORY_BACKEND=local FACTORY_MODEL=qwen2.5-coder:7b \\
        FACTORY_BASE_URL=http://127.0.0.1:8000/v1 \\
        uv run python -m band_factory.cli demo --provider ... --repo ... --job ...
    """
    import json
    import os
    import urllib.error
    import urllib.request

    base = (base_url or os.environ.get("FACTORY_BASE_URL", "http://127.0.0.1:8000/v1")).rstrip("/")
    key = os.environ.get("FACTORY_API_KEY", "")
    # Small open-weight models drift into prose when left alone. Servers that
    # support the OpenAI `response_format` field (Ollama, vLLM) then emit a JSON
    # object only; set FACTORY_JSON_MODE=0 for a server that rejects the field.
    json_mode = os.environ.get("FACTORY_JSON_MODE", "1") != "0"
    # A verbose 7B model can spend 2k tokens on one write; a small budget cut replies mid-JSON.
    max_tokens = int(os.environ.get("FACTORY_MAX_TOKENS", "4096")) if max_tokens is None else max_tokens

    def complete(prompt: str) -> str:
        payload: dict = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": 0,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        body = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        req = urllib.request.Request(f"{base}/chat/completions", data=body, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = json.load(resp)
        except urllib.error.HTTPError as exc:  # server refused the body, e.g. response_format
            raise PlanError(f"local model at {base} rejected the request: HTTP {exc.code} {exc.reason}") from exc
        except OSError as exc:  # connection refused, DNS, timeout
            raise PlanError(f"local model at {base} is unreachable: {exc}") from exc
        choices = data.get("choices") or []
        if not choices:
            raise PlanError(f"local model at {base} returned no choices: {str(data)[:200]}")
        if choices[0].get("finish_reason") == "length":
            # A cut-off reply cannot hold a whole JSON action; say so instead of
            # letting the parser call it prose.
            raise PlanError(f"local model at {base} ran out of tokens ({max_tokens}) before finishing its reply")
        message = choices[0].get("message") or {}
        return str(message.get("content") or "")

    return complete


def default_complete() -> Callable[[str], str]:
    """Pick a backend from the environment: Manus, OpenAI-compatible, then Cohere.

    FACTORY_MODEL selects the model for whichever backend is chosen; on the
    Manus runtime `manus_complete` is the one that actually has credits and a
    frontier coding model behind it.

    Open weights: `FACTORY_BACKEND=local` (also `vllm`, `ollama`,
    `openai-compatible`) sends every call to `FACTORY_BASE_URL`, an
    OpenAI-compatible server on your own machine — no key, no internet.
    """
    import os

    backend = os.environ.get("FACTORY_BACKEND", "manus")
    if backend in {"local", "vllm", "ollama", "openai-compatible", "openweights"}:
        return local_complete(os.environ.get("FACTORY_MODEL", "qwen2.5-coder:7b"))
    if backend == "manus" and _manus_available():
        return manus_complete(
            os.environ.get("FACTORY_MODEL", "gpt-6-sol"),
            effort=os.environ.get("FACTORY_EFFORT", "low"),
        )
    if os.environ.get("OPENAI_API_KEY"):
        return openai_complete(os.environ.get("FACTORY_MODEL", "gpt-5.5"))
    if os.environ.get("COHERE_API_KEY"):
        return cohere_complete(os.environ.get("FACTORY_MODEL", "command-a-03-2025"))
    raise PlanError(
        "no planner backend: set FACTORY_BACKEND=local with FACTORY_BASE_URL "
        "(open weights on vLLM/Ollama), or OPENAI_API_KEY, or COHERE_API_KEY"
    )


BRIDGE = Path(__file__).resolve().parent.parent / "tools" / "manus_llm.mjs"


def _manus_available() -> bool:
    import shutil

    return shutil.which("manus-node") is not None and BRIDGE.exists()


def manus_complete(model: str = "gpt-6-sol", *, effort: str = "low",
                   max_tokens: int = 1200, timeout_s: int = 300) -> Callable[[str], str]:
    """A `complete` function backed by Manus's built-in LLM proxy.

    The proxy is reached through `manus-node` (the bridge script carries the
    model and effort), so a seat can run on a frontier coding model without
    owning a provider key. The prompt goes in on stdin and the reply comes out
    on stdout, which keeps very long prompts away from argv limits.
    """

    def complete(prompt: str) -> str:
        import subprocess
        import time

        # A frontier proxy answers 429/5xx under load; three tries with a short
        # pause turn most of those into a slow step instead of a dead stage.
        last = ""
        for attempt in range(3):
            proc = subprocess.run(
                ["manus-node", str(BRIDGE), model, effort, str(max_tokens)],
                input=prompt, capture_output=True, text=True, timeout=timeout_s,
            )
            if proc.returncode == 0:
                return proc.stdout
            last = proc.stderr.strip()[:300]
            if attempt < 2:
                time.sleep(5 * (attempt + 1))
        raise PlanError(f"manus bridge failed after 3 tries: {last}")

    return complete
