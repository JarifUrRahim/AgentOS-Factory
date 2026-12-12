"""Round-trip and rejection tests for the four room contracts."""

from __future__ import annotations

from dataclasses import replace

import pytest

from band_factory.protocol import (
    Finding,
    Handoff,
    Outcome,
    ProtocolError,
    Severity,
    StateUpdate,
    Ticket,
    Verdict,
    parse_any,
    strip_mentions,
)


def test_strip_mentions_drops_only_the_leading_addresses():
    assert strip_mentions("@rashik/architect @builder TICKET S1") == "TICKET S1"
    assert strip_mentions("TICKET S1") == "TICKET S1"


def test_ticket_round_trip():
    ticket = Ticket(
        stage="S3",
        attempt=1,
        goal="Users can log in with email and password.",
        acceptance_test="`pytest tests/test_login.py -q` -> 4 passed",
        branch="stage/s3",
        files_in_scope="app/auth/, tests/test_login.py",
    )
    parsed = Ticket.parse(ticket.render())
    assert parsed == ticket


def test_ticket_rejects_missing_acceptance_test():
    text = Ticket("S1", 1, "goal", "cmd", "stage/s1", "app/").render()
    broken = text.replace("Acceptance test: cmd", "Acceptance test:")
    with pytest.raises(ProtocolError, match="acceptance_test"):
        Ticket.parse(broken)


def test_ticket_rejects_attempt_zero():
    text = Ticket("S1", 1, "g", "c", "stage/s1", "app/").render()
    with pytest.raises(ProtocolError, match="attempt"):
        Ticket.parse(text.replace("attempt 1", "attempt 0"))


def test_handoff_round_trip():
    handoff = Handoff(
        stage="S3",
        commit="3f2a91c",
        changed=["app/auth/login.py: session cookie", "tests/test_login.py: happy path"],
        commands=["make migrate -> OK", "pytest -q -> 12 passed"],
        gate="runs/2026-12-14/S3/gate.json",
        gaps=["no rate limiting yet"],
    )
    parsed = Handoff.parse(handoff.render())
    assert parsed.stage == handoff.stage
    assert parsed.commit == handoff.commit
    assert parsed.changed == handoff.changed
    assert parsed.commands == handoff.commands
    assert parsed.gate == handoff.gate
    assert parsed.gaps == handoff.gaps


def test_handoff_rejects_summary_without_commands():
    text = Handoff("S3", "3f2a91c", ["a"], ["pytest -> ok"], "gate.json").render()
    broken = text.split("Commands run and results:")[0] + "Gate: gate.json"
    with pytest.raises(ProtocolError, match="pasted output"):
        Handoff.parse(broken)


def test_handoff_rejects_non_sha_commit():
    text = Handoff("S3", "3f2a91c", ["a"], ["cmd -> ok"], "gate.json").render()
    with pytest.raises(ProtocolError, match="commit"):
        Handoff.parse(text.replace("Commit: 3f2a91c", "Commit: latest"))


def test_verdict_fail_round_trip():
    verdict = Verdict(
        stage="S3",
        outcome=Outcome.FAIL,
        criteria=["login works -> met -> test_login.py::test_happy", "idempotent seed -> not met"],
        findings=[
            Finding(Severity.BLOCKER, "seed leaves an empty table on a second run: `make seed` twice"),
            Finding(Severity.RISK, "session cookie has no SameSite flag"),
        ],
        clean_checkout="yes (3f2a91c, 2026-12-14T10:12:00Z)",
        next_step="@builder fix 1 and 2, then re-submit HANDOFF.",
    )
    parsed = Verdict.parse(verdict.render())
    # the mention in Next is a routing hint, not content: it is stripped on parse
    assert parsed == replace(verdict, next_step="fix 1 and 2, then re-submit HANDOFF.")


def test_verdict_fail_requires_a_blocker():
    text = Verdict(
        "S3", Outcome.FAIL, ["c -> not met"], [Finding(Severity.RISK, "minor")], "yes (abc1234)"
    ).render()
    with pytest.raises(ProtocolError, match="BLOCKER"):
        Verdict.parse(text)


def test_verdict_pass_cannot_carry_a_blocker():
    text = Verdict(
        "S3", Outcome.PASS, ["c -> met"], [Finding(Severity.BLOCKER, "contradiction")], "yes (abc1234)"
    ).render()
    with pytest.raises(ProtocolError, match="PASS"):
        Verdict.parse(text)


def test_verdict_requires_clean_checkout_rerun():
    text = Verdict("S3", Outcome.PASS, ["c -> met"], [], "").render()
    with pytest.raises(ProtocolError, match="clean checkout"):
        Verdict.parse(text)


def test_state_round_trip():
    state = StateUpdate(
        after_stage="S3",
        passed=["S1", "S2", "S3"],
        open_risks=["login rate limit missing"],
        next_step="S4 (depends on S3 merge, done at 3f2a91c)",
        budget_used="38% time, 31% cost",
    )
    assert StateUpdate.parse(state.render()) == state


def test_parse_any_dispatches_on_keyword():
    assert isinstance(parse_any(Ticket("S1", 1, "g", "c", "stage/s1", "app/").render()), Ticket)
    assert isinstance(
        parse_any(Handoff("S1", "abc1234", ["a"], ["cmd -> ok"], "gate.json").render()), Handoff
    )
    with pytest.raises(ProtocolError, match="none of"):
        parse_any("just chatting")


def test_bind_prepends_every_mention_chip_and_the_contract_still_parses():
    """BAND puts the mentioned participants in front of the body, so a TICKET
    arrives as '@Jarif Ur Rahim @Builder Board is ready.\n\n@builder TICKET S1 ...'."""
    t = Ticket("S1", 1, "health", "pytest -q -> 2 passed", "stage/s1", "app/")
    delivered = "@Jarif Ur Rahim @Builder Board is ready.\n\n" + t.render()
    assert Ticket.parse(delivered) == t
