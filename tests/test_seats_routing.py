"""Routing tests: the Conductor names a seat, BAND needs an agent id."""

from __future__ import annotations

from pathlib import Path

from band_factory.conductor import Conductor
from band_factory.seats import load_seat_ids, route_mentions
from band_factory.stages import Board, Stage

SEATS = {"architect": "id-arch", "builder": "id-builder", "verifier": "id-ver", "scribe": "id-scribe"}


def test_ticket_goes_to_the_builder_and_copies_the_human():
    assert route_mentions("@builder TICKET S1 / attempt 1", SEATS, "human") == ["id-builder", "human"]


def test_unknown_mention_falls_back_to_the_sender():
    assert route_mentions("@someone hello", SEATS, "human") == ["human"]


def test_mention_with_handle_prefix():
    assert route_mentions("@rashik/verifier VERDICT S1: PASS", SEATS, "human")[0] == "id-ver"


def test_mentioning_the_sender_does_not_duplicate():
    assert route_mentions("@rashik/conductor STATE", SEATS, "id-con") == ["id-con"]


def test_no_mention_uses_sender():
    assert route_mentions("plain text", SEATS, "human") == ["human"]


def test_load_seat_ids_reads_yaml(tmp_path: Path):
    cfg = tmp_path / "agent_config.yaml"
    cfg.write_text(
        'architect:\n  agent_id: "a1"\n  api_key: "k"\nbuilder:\n  agent_id: "b1"\n  api_key: "k"\n'
    )
    assert load_seat_ids(cfg) == {"architect": "a1", "builder": "b1"}
    assert load_seat_ids(tmp_path / "missing.yaml") == {}
    assert load_seat_ids(None) == {}


def board() -> Board:
    return Board([Stage("S1", "Health", "pytest -q -> 1 passed", "app/")])


def test_run_dispatches_the_first_stage():
    conductor = Conductor(board())
    decision = conductor.handle("@conductor RUN")
    assert "@builder TICKET S1 / attempt 1" in decision.text
    assert decision.done is False


def test_run_twice_does_not_dispatch_twice():
    conductor = Conductor(board())
    conductor.handle("RUN")
    second = conductor.handle("RUN")
    assert "All stages merged" not in second.text
    # S1 is already DISPATCHED, so nothing new is dispatched
    assert "TICKET S1 / attempt 2" not in second.text
