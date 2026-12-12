"""Executor tests: a scripted model, a real worktree, real commands."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from band_factory.executor import Action, ExecError, Executor
from band_factory.protocol import Ticket


def ticket() -> Ticket:
    return Ticket("S1", 1, "Health endpoint", "cat ok.txt -> fine", "stage/s1", "ok.txt")


def script(*actions: dict) -> callable:
    queue = [json.dumps(a) for a in actions]
    prompts: list[str] = []

    def complete(prompt: str) -> str:
        prompts.append(prompt)
        return queue.pop(0) if queue else '{"tool": "done", "summary": "out of script"}'

    complete.prompts = prompts
    return complete


def test_write_then_run_then_done(tmp_path: Path):
    executor = Executor(tmp_path, script(
        {"tool": "write", "path": "ok.txt", "content": "fine\n"},
        {"tool": "run", "command": "cat ok.txt"},
        {"tool": "done", "summary": "wrote ok.txt, cat prints fine"},
    ))
    result = executor.run(ticket())
    assert result.done and not result.blocked
    assert (tmp_path / "ok.txt").read_text() == "fine\n"
    assert result.commands == ["cat ok.txt"]
    assert result.files_written == ["ok.txt"]
    assert "exit 0" in result.steps[1].observation
    assert len(result.steps) == 2


def test_path_escape_is_refused(tmp_path: Path):
    executor = Executor(tmp_path, script(
        {"tool": "write", "path": "../../etc/passwd", "content": "x"},
        {"tool": "read", "path": "/etc/passwd"},
        {"tool": "done", "summary": "tried"},
    ))
    result = executor.run(ticket())
    assert result.steps[0].observation.startswith("REFUSED")
    assert result.steps[1].observation.startswith("REFUSED")
    assert not (tmp_path.parent.parent / "etc").exists()


@pytest.mark.parametrize("command", ["git push origin main", "sudo rm x", "pip install x", "curl http://x"])
def test_dangerous_commands_are_refused(tmp_path: Path, command: str):
    executor = Executor(tmp_path, script(
        {"tool": "run", "command": command},
        {"tool": "done", "summary": "blocked"},
    ))
    result = executor.run(ticket())
    assert "not allowed" in result.steps[0].observation


def test_repeated_action_ends_the_run(tmp_path: Path):
    same = {"tool": "list", "path": "."}
    executor = Executor(tmp_path, script(same, same, same))
    result = executor.run(ticket())
    assert result.blocked
    assert "repeated" in result.summary
    assert len(result.steps) == 2


def test_step_budget_is_enforced(tmp_path: Path):
    actions = [{"tool": "list", "path": "."} for _ in range(5)]
    # alternate the path so nothing counts as a repeat
    actions = [{"tool": "list", "path": p} for p in [".", ".", "sub", "sub", "x"]]
    (tmp_path / "sub").mkdir()
    executor = Executor(tmp_path, script(*actions), max_steps=3)
    result = executor.run(ticket())
    assert result.blocked
    assert "budget" in result.summary


def test_blocked_summary_is_flagged(tmp_path: Path):
    # the first BLOCKED is challenged once; the second one is believed
    executor = Executor(tmp_path, script(
        {"tool": "done", "summary": "BLOCKED: no pytest in the repo"},
        {"tool": "done", "summary": "BLOCKED: no pytest in the repo"},
    ))
    result = executor.run(ticket())
    assert result.blocked
    assert "no pytest" in result.summary


def test_reply_without_json_is_a_clean_block(tmp_path: Path):
    executor = Executor(tmp_path, lambda _p: "I will now write the file.")
    result = executor.run(ticket())
    assert result.blocked
    assert "no JSON action" in result.summary


def test_prompt_carries_ticket_and_tree(tmp_path: Path):
    (tmp_path / "app.py").write_text("x")
    complete = script({"tool": "done", "summary": "ok"})
    Executor(tmp_path, complete).run(ticket())
    prompt = complete.prompts[0]
    assert "TICKET S1 / attempt 1" in prompt
    assert "cat ok.txt -> fine" in prompt
    assert "app.py" in prompt


def test_action_parse_takes_the_last_object():
    text = 'thinking {"tool": "list", "path": "a"} then {"tool": "done", "summary": "x"}'
    action = Action.parse(text)
    assert action.tool == "done"


def test_unknown_tool_is_refused(tmp_path: Path):
    executor = Executor(tmp_path, script({"tool": "deploy", "x": 1}, {"tool": "done", "summary": "x"}))
    result = executor.run(ticket())
    assert "unknown tool" in result.steps[0].observation


def test_read_missing_file(tmp_path: Path):
    executor = Executor(tmp_path, script({"tool": "read", "path": "nope.py"},
                                         {"tool": "done", "summary": "x"}))
    result = executor.run(ticket())
    assert result.steps[0].observation.startswith("no such file")


def test_action_parse_survives_fences_nesting_and_prose():
    from band_factory.executor import Action

    fenced = 'Here you go:\n```json\n{"tool": "read", "path": "a.py"}\n```'
    assert Action.parse(fenced).tool == "read"
    nested = 'Sure {"tool": "write", "path": "a.py", "content": "d = {1: 2}\\n"}'
    assert Action.parse(nested).args["content"] == "d = {1: 2}\n"
    prose = 'I will now write the file. {"tool": "list", "path": "."} Done.'
    assert Action.parse(prose).args["path"] == "."


def test_a_prose_reply_gets_a_nudge_instead_of_a_block(tmp_path: Path):
    from band_factory.executor import Executor
    from band_factory.protocol import Ticket

    replies = iter([
        "I think the best next step is to read the test file first.",
        '{"tool": "write", "path": "ok.txt", "content": "hi"}',
        '{"tool": "done", "summary": "wrote ok.txt"}',
    ])
    ex = Executor(tmp_path, lambda _p: next(replies))
    ticket = Ticket("S1", 1, "create ok.txt", "cat ok.txt -> hi", "stage/s1", ".")
    result = ex.run(ticket)
    assert result.done and not result.blocked
    assert (tmp_path / "ok.txt").read_text() == "hi"
    assert any("parser:" in step.observation for step in result.steps)


def test_an_early_block_is_challenged_once(tmp_path: Path):
    from band_factory.executor import Executor
    from band_factory.protocol import Ticket

    replies = iter([
        '{"tool": "done", "summary": "BLOCKED: the tools returned no output"}',
        '{"tool": "write", "path": "ok.txt", "content": "hi"}',
        '{"tool": "done", "summary": "wrote ok.txt"}',
    ])
    ex = Executor(tmp_path, lambda _p: next(replies))
    ticket = Ticket("S1", 1, "create ok.txt", "cat ok.txt -> hi", "stage/s1", ".")
    result = ex.run(ticket)
    assert result.done and not result.blocked
    assert any(step.tool == "note" for step in result.steps)
