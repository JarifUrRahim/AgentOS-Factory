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


def test_conductor_answers_a_seat_only_in_protocol():
    """A Verifier's PASS moves the Board; a seat's small talk does not."""
    from band_factory.seats import conductor_should_answer

    verdict = (
        "@conductor VERDICT S1: PASS\n"
        "Criteria check:\n  - tests/test_slug.py -> 3 passed\n"
        "Findings: none\n"
        "Re-run performed on clean checkout: 3 passed"
    )
    status = "@conductor STATUS S1: BLOCKED by the Builder after 3 steps."
    assert conductor_should_answer(verdict, from_seat=True) is True
    assert conductor_should_answer(status, from_seat=True) is True
    assert conductor_should_answer("nothing to do with that message yet", from_seat=True) is False
    assert conductor_should_answer("RUN", from_seat=False) is True
    assert conductor_should_answer("build me a link shortener", from_seat=False) is True


def test_seen_survives_a_restart(tmp_path):
    """A seat that reconnects must not re-run a message it already answered."""
    from band_factory.seats import Seen

    path = tmp_path / "seen.json"
    first = Seen(path=path)
    assert first.fresh("m-1") is True
    assert first.fresh("m-1") is False

    reborn = Seen(path=path)
    assert reborn.fresh("m-1") is False
    assert reborn.fresh("m-2") is True


def test_seat_backend_pins_one_seat(monkeypatch):
    from band_factory import seats

    env: dict[str, str] = {}
    seats.apply_backend("local", "qwen2.5-coder:7b", "http://127.0.0.1:11434/v1", env)
    assert env == {
        "FACTORY_BACKEND": "local",
        "FACTORY_MODEL": "qwen2.5-coder:7b",
        "FACTORY_BASE_URL": "http://127.0.0.1:11434/v1",
    }
    env = {"FACTORY_BACKEND": "manus"}
    seats.apply_backend(None, None, None, env)
    assert env == {"FACTORY_BACKEND": "manus"}
