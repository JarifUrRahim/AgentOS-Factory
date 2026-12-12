"""Seat wiring tests: a room message in, the right protocol message out.

No BAND connection: the graph factory is given a fake `band_send_message`, the
same seam the adapter uses, so the routing can be tested offline.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage

from band_factory.protocol import Handoff, Ticket
from band_factory.seats import (
    build_conductor_factory,
    build_builder_factory,
    build_scribe_factory,
    build_verifier_factory,
    job_tickets,
    parse_turn,
    route_mentions,
)


class FakeSend:
    name = "band_send_message"

    def __init__(self):
        self.calls: list[dict] = []

    async def ainvoke(self, args: dict):
        self.calls.append(args)
        return "ok"


_counter = {"n": 0}


def turn(sender_id: str, content: str) -> HumanMessage:
    _counter["n"] += 1
    rec = {"message_id": f"m{_counter['n']}", "sender_id": sender_id, "sender_name": "Jarif",
           "sender_type": "User", "content": content}
    return HumanMessage(content=f"## Current input messages (1)\n{json.dumps(rec)}")


CONFIG = """\
Architect:
  agent_id: a-arch
Conductor:
  agent_id: a-cond
Builder:
  agent_id: a-build
Verifier:
  agent_id: a-ver
Scribe:
  agent_id: a-scribe
"""


@pytest.fixture
def room(tmp_path: Path) -> Path:
    cfg = tmp_path / "agent_config.yaml"
    cfg.write_text(CONFIG)
    return cfg


def test_route_mentions_maps_a_seat_name_to_its_id(room: Path):
    ids = {"builder": "a-build", "verifier": "a-ver"}
    assert route_mentions("@builder TICKET S1", ids, "human") == ["a-build", "human"]
    assert route_mentions("@rashik/verifier HANDOFF S1", ids, "human") == ["a-ver", "human"]
    assert route_mentions("hello", ids, "human") == ["human"]


def test_job_tickets_match_the_plan(tmp_path: Path):
    job = tmp_path / "demo.job"
    job.write_text("S1 | health endpoint | pytest tests/test_health.py -q -> 2 passed | app/\n")
    tickets = job_tickets(str(job))
    assert tickets["S1"].acceptance_test == "pytest tests/test_health.py -q -> 2 passed"
    assert tickets["S1"].branch == "stage/s1"


def test_scribe_sends_a_state_built_from_the_ledger(room: Path, tmp_path: Path):
    ledger = tmp_path / "L.jsonl"
    ledger.write_text(json.dumps({"ts": "t", "actor": "conductor", "action": "dispatch",
                                  "stage": "S1", "attempt": 1}) + "\n")
    send = FakeSend()
    graph = build_scribe_factory(str(ledger), room)([send])
    asyncio.run(graph.ainvoke({"messages": [turn("human", "@scribe what is the state?")]},
                              config={"configurable": {"thread_id": "t"}}))
    text = send.calls[-1]["content"]
    assert text.startswith("@conductor STATE after S1")
    assert "S1 in flight" in text
    assert send.calls[-1]["mentions"] == ["a-cond", "human"]


def test_builder_rejects_a_message_that_is_not_a_ticket(room: Path, tmp_path: Path):
    send = FakeSend()
    graph = build_builder_factory("jobs/none.job", str(tmp_path / "L.jsonl"), room,
                                  str(tmp_path))( [send] )
    asyncio.run(graph.ainvoke({"messages": [turn("human", "@builder hello there")]},
                              config={"configurable": {"thread_id": "t"}}))
    # silence, not an error reply: an error reply is what starts an agent loop
    assert send.calls == []


def test_verifier_rejects_a_message_that_is_not_a_handoff(room: Path, tmp_path: Path):
    job = tmp_path / "demo.job"
    job.write_text("S1 | health | pytest -q -> 2 passed | app/\n")
    send = FakeSend()
    graph = build_verifier_factory(str(job), str(tmp_path / "L.jsonl"), room,
                                   str(tmp_path))([send])
    asyncio.run(graph.ainvoke({"messages": [turn("human", "@verifier hi")]},
                              config={"configurable": {"thread_id": "t"}}))
    assert send.calls == []


def test_a_ticket_round_trips_through_the_room_format():
    t = Ticket("S2", 2, "login flow", "pytest -q -> 5 passed", "stage/s2", "app/auth")
    assert Ticket.parse(t.render()) == t


def test_the_conductor_never_answers_chatter_or_a_seat_run(room: Path, tmp_path: Path):
    job = tmp_path / "demo.job"
    job.write_text("S1 | health | pytest -q -> 2 passed | app/\n")
    ledger = tmp_path / "L.jsonl"
    send = FakeSend()
    graph = build_conductor_factory(str(job), str(ledger), room)([send])

    # a seat talking about nothing must not get an answer
    asyncio.run(graph.ainvoke({"messages": [turn("a-build", "@conductor could not read that")]},
                              config={"configurable": {"thread_id": "t"}}))
    # and a seat cannot start a run; only a human can
    asyncio.run(graph.ainvoke({"messages": [turn("a-build", "@conductor RUN")]},
                              config={"configurable": {"thread_id": "t"}}))
    assert send.calls == []

    asyncio.run(graph.ainvoke({"messages": [turn("human", "@conductor RUN")]},
                              config={"configurable": {"thread_id": "t"}}))
    assert "TICKET S1 / attempt 1" in send.calls[-1]["content"]


def test_a_human_task_is_planned_and_dispatched(room: Path, tmp_path: Path):
    job = tmp_path / "demo.job"
    job.write_text("S1 | health | pytest -q -> 2 passed | app/\n")
    planned = {}

    class FakePlanner:
        def plan(self, text):
            from band_factory.stages import Stage

            planned["text"] = text
            return [Stage("S9", "add /ping", "pytest -q -> 1 passed", "app/")]

    from band_factory.conductor import Conductor
    from band_factory.stages import Board

    conductor = Conductor(Board([], ledger_path=tmp_path / "L.jsonl"), planner=FakePlanner())
    decision = conductor.start_job("please add a /ping endpoint")
    assert planned["text"] == "please add a /ping endpoint"
    assert "TICKET S9 / attempt 1" in decision.text
