"""Conductor decisions: dispatch, repair, re-plan, and the finish line."""

from __future__ import annotations

import pytest

from band_factory.conductor import Conductor, RulePlanner
from band_factory.protocol import Finding, Outcome, Severity, Verdict
from band_factory.stages import Board, Status

JOB = """
S1 | Health endpoint | pytest tests/test_health.py -q -> 2 passed | app/
S2 | Login | pytest tests/test_login.py -q -> 4 passed | app/auth/ | S1
"""


def board(max_repairs: int = 3) -> Board:
    return Board(RulePlanner().plan(JOB), max_repairs=max_repairs)


def verdict(stage: str, outcome: Outcome, findings=None) -> Verdict:
    return Verdict(stage, outcome, ["criterion -> met"], findings or [], "yes (abc1234)")


def test_rule_planner_reads_dependencies():
    stages = RulePlanner().plan(JOB)
    assert [s.id for s in stages] == ["S1", "S2"]
    assert stages[1].depends_on == ["S1"]


def test_first_dispatch_renders_a_ticket():
    decision = Conductor(board()).dispatch_next()
    assert "TICKET S1 / attempt 1" in decision.text
    assert "Acceptance test: pytest tests/test_health.py" in decision.text
    assert decision.done is False


def test_pass_merges_and_dispatches_the_next_stage():
    b = board()
    c = Conductor(b)
    c.dispatch_next()
    b.handoff("S1", "3f2a91c")
    decision = c.handle(verdict("S1", Outcome.PASS).render())
    assert b.stages["S1"].status is Status.MERGED
    assert "TICKET S2 / attempt 1" in decision.text
    assert "S1 merged at 3f2a91c" in decision.text


def test_fail_sends_a_repair_ticket_quoting_the_findings():
    b = board()
    c = Conductor(b)
    c.dispatch_next()
    b.handoff("S1", "3f2a91c")
    decision = c.handle(
        verdict("S1", Outcome.FAIL, [Finding(Severity.BLOCKER, "seed not idempotent")]).render()
    )
    assert "Repair round 2" in decision.text
    assert "seed not idempotent" in decision.text
    assert "TICKET S1 / attempt 2" in decision.text
    assert b.stages["S1"].status is Status.DISPATCHED


def test_block_asks_for_a_replan():
    b = board(max_repairs=1)
    c = Conductor(b)
    c.dispatch_next()
    b.handoff("S1", "3f2a91c")
    decision = c.handle(
        verdict("S1", Outcome.FAIL, [Finding(Severity.BLOCKER, "still broken")]).render()
    )
    assert decision.text.startswith("@architect RE-PLAN S1")
    assert b.stages["S1"].status is Status.BLOCKED


def test_all_stages_merged_ends_with_a_state_report():
    b = board()
    c = Conductor(b)
    c.dispatch_next()
    b.handoff("S1", "3f2a91c")
    c.handle(verdict("S1", Outcome.PASS).render())
    b.handoff("S2", "9b1c004")
    decision = c.handle(verdict("S2", Outcome.PASS).render())
    assert decision.done is True
    assert "STATE after S2" in decision.text
    assert "Passed: S1, S2" in decision.text


def test_conductor_refuses_unrelated_chatter():
    decision = Conductor(board()).handle("hello there")
    assert "I only act on TICKET, HANDOFF, VERDICT or STATE" in decision.text


def test_conductor_reports_state_when_asked():
    b = board()
    c = Conductor(b)
    c.dispatch_next()
    decision = c.handle("STATE after planning\nPassed: none\nOpen risks: none\nNext: S1\nBudget used: 0%")
    assert "STATE after planning" in decision.text
    assert "Next: S1 in progress (dispatched)" in decision.text


def test_planner_rejects_a_malformed_line():
    with pytest.raises(ValueError, match="4 fields"):
        RulePlanner().plan("S1 | only | three")
