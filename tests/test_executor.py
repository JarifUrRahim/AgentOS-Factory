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


def test_builder_prompt_forbids_doc_files():
    from band_factory import executor

    assert "Never write status, handoff, notes, report or README files" in executor.SYSTEM


def test_builder_prompt_nudges_a_read_before_writing(tmp_path: Path):
    from band_factory.executor import Executor
    from band_factory.protocol import Ticket

    t = Ticket(stage="S1", attempt=1, goal="g", acceptance_test="pytest -q -> 1 passed",
               branch="stage/s1", files_in_scope="app/")
    ex = Executor(tmp_path, lambda p: '{"tool": "done", "summary": "x"}')
    assert "You have not read any file yet" in ex._prompt(t, [])
    read = ['[1] read app/x.py\n-> hello']
    assert "You have not read any file yet" not in ex._prompt(t, read)


def test_identical_rewrite_after_failure_gets_a_nudge(tmp_path: Path):
    """A model that rewrites the same file after a failure is told to read the
    failure first; only a second identical repeat blocks the ticket."""
    from band_factory.executor import Executor
    from band_factory.protocol import Ticket

    w = '{"tool": "write", "path": "a.txt", "content": "x"}'
    done = '{"tool": "done", "summary": "ok"}'
    answers = iter([w, w, w, w])
    ex = Executor(tmp_path, lambda p: next(answers), max_steps=6)
    t = Ticket(stage="S1", attempt=1, goal="g", acceptance_test="true -> 0",
               branch="stage/s1", files_in_scope=".")
    r = ex.run(t)
    assert r.blocked or not r.done
    notes = [s for s in r.steps if s.tool == "note"]
    assert notes and "same file content" in notes[0].observation


def test_a_backend_error_is_retried_then_reported(tmp_path: Path):
    """An open-weight server that drops out must not crash the Builder seat."""
    calls = {"n": 0}

    def flaky(prompt: str) -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("local model ran out of tokens (2000)")
        return '{"tool": "done", "summary": "ok"}'

    result = Executor(tmp_path, flaky).run(ticket())
    assert result.done and not result.blocked
    assert "ran out of tokens" in result.steps[0].observation


def test_three_backend_errors_end_in_an_honest_block(tmp_path: Path):
    def dead(prompt: str) -> str:
        raise RuntimeError("local model at http://127.0.0.1:11434/v1 is unreachable")

    result = Executor(tmp_path, dead).run(ticket())
    assert result.blocked and not result.done
    assert "BLOCKED: model backend failed" in result.summary
    assert "unreachable" in result.summary


def test_a_stub_rewrite_of_a_larger_file_is_refused_once(tmp_path: Path):
    (tmp_path / "lib.py").write_text("def f():\n    return 1\n" + "# filler\n" * 40)
    original = (tmp_path / "lib.py").read_text()
    stub = {"tool": "write", "path": "lib.py", "content": "def f():\n    return 2\n"}
    stub2 = {**stub, "content": "def f():\n    return 3\n"}
    executor = Executor(tmp_path, script(stub, stub, stub2, {"tool": "done", "summary": "done"}))
    result = executor.run(ticket())
    assert "NOT WRITTEN" in result.steps[0].observation
    assert len(original) > 200
    assert result.steps[1].tool == "note"  # identical-write nudge
    assert result.steps[2].observation.startswith("wrote")  # the third try is accepted
    assert (tmp_path / "lib.py").read_text() == stub2["content"]
