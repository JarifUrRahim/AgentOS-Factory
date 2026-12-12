"""State machine tests: happy path, repair loop, blocking, ordering rules."""

from __future__ import annotations

import json

import pytest

from band_factory.protocol import Finding, Outcome, Severity, Verdict
from band_factory.stages import Board, Stage, StageError, Status


def make_board(**kwargs) -> Board:
    return Board(
        [
            Stage("S1", "Health endpoint", "pytest tests/test_health.py -q -> 2 passed", "app/"),
            Stage("S2", "Login", "pytest tests/test_login.py -q -> 4 passed", "app/auth/", depends_on=["S1"]),
        ],
        **kwargs,
    )


def verdict(stage: str, outcome: Outcome, findings: list[Finding] | None = None) -> Verdict:
    return Verdict(stage, outcome, ["criterion -> met"], findings or [], "yes (abc1234)")


def test_happy_path_through_merge():
    board = make_board()
    board.dispatch("S1")
    board.handoff("S1", "3f2a91c")
    assert board.verdict(verdict("S1", Outcome.PASS)) is Status.VERIFIED
    board.merge("S1", "3f2a91c")
    assert board.summary()["S1"] == "MERGED"
    assert board.next_stage().id == "S2"


def test_dependencies_gate_dispatch():
    board = make_board()
    with pytest.raises(StageError, match="depends on unmerged"):
        board.dispatch("S2")


def test_handoff_requires_dispatch():
    board = make_board()
    with pytest.raises(StageError, match="needs a DISPATCHED stage"):
        board.handoff("S1", "3f2a91c")


def test_a_verdict_after_an_unseen_handoff_is_accepted():
    # The Builder runs in another process; its HANDOFF is in the ledger, not in
    # this Board's memory. The Board accepts the event instead of deadlocking.
    board = make_board()
    board.dispatch("S1")
    assert board.verdict(verdict("S1", Outcome.PASS)) is Status.VERIFIED


def test_a_verdict_for_a_pending_stage_is_an_error():
    board = make_board()
    with pytest.raises(StageError, match="needs an IMPLEMENTED stage"):
        board.verdict(verdict("S1", Outcome.PASS))


def test_fail_sends_stage_back_for_repair():
    board = make_board()
    board.dispatch("S1")
    board.handoff("S1", "3f2a91c")
    fail = verdict("S1", Outcome.FAIL, [Finding(Severity.BLOCKER, "seed not idempotent")])
    assert board.verdict(fail) is Status.FAILED
    ticket = board.dispatch("S1")
    assert ticket.attempt == 2
    assert "attempt 2" in ticket.render()


def test_stage_blocks_after_max_repairs():
    board = make_board(max_repairs=2)
    blocker = [Finding(Severity.BLOCKER, "still broken")]
    for attempt in (1, 2):
        board.dispatch("S1")
        board.handoff("S1", "3f2a91c")
        status = board.verdict(verdict("S1", Outcome.FAIL, blocker))
    assert status is Status.BLOCKED
    assert board.blocked()[0].id == "S1"
    assert board.next_stage() is None


def test_merge_requires_a_pass():
    board = make_board()
    board.dispatch("S1")
    board.handoff("S1", "3f2a91c")
    with pytest.raises(StageError, match="only a VERIFIED stage"):
        board.merge("S1", "3f2a91c")


def test_ledger_written_as_jsonl(tmp_path):
    path = tmp_path / "LEDGER.jsonl"
    board = make_board(ledger_path=path)
    board.dispatch("S1")
    board.handoff("S1", "3f2a91c")
    board.verdict(verdict("S1", Outcome.PASS))
    board.merge("S1", "3f2a91c")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [r["action"] for r in rows] == ["dispatch", "handoff", "verdict", "merge"]
    assert rows[0]["actor"] == "conductor"
    assert rows[2]["actor"] == "verifier"


def test_the_conductor_answers_out_of_order_messages_instead_of_crashing():
    from band_factory.conductor import Conductor
    from band_factory.protocol import Finding, Severity, Verdict

    board = make_board()
    conductor = Conductor(board)
    decision = conductor.handle(Verdict("S1", Outcome.PASS, ["checked"],
                                        [], "yes").render())
    assert "out of order" in decision.text


def test_the_conductor_says_nothing_about_a_handoff():
    from band_factory.conductor import Conductor
    from band_factory.protocol import Handoff

    conductor = Conductor(make_board())
    h = Handoff("S1", "3f2a91c", ["app/x.py"], ["$ pytest -q"], "gate.json")
    assert conductor.handle(h.render()).text == ""
