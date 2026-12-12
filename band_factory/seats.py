"""Band Factory seats — connect a BAND agent identity to a room.

This is the first, deliberately small version: it proves the transport
(BAND SDK -> WebSocket -> mention routing -> room reply) before any
planning logic sits on top of it. The graph below is a placeholder that
acknowledges what it hears; `protocol.py` and `stages.py` will replace it.

The adapter hands the graph one user turn in this shape:

    ## Current input messages (N)
    {"message_id": ..., "sender_id": ..., "sender_name": ..., "content": ...}
    ...

so the parser below is the seam every later stage reuses.

Run:
    uv run python -m band_factory.seats architect
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph

from band import Agent, configure_logging
from band.adapters.langgraph import LangGraphAdapter

from band_factory.conductor import Conductor, RulePlanner
from band_factory.protocol import strip_mentions
from band_factory.stages import Board

configure_logging(logging.INFO)

log = logging.getLogger("band_factory")
log.setLevel(logging.INFO)
if not log.handlers:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    log.addHandler(handler)


@dataclass(frozen=True)
class Inbound:
    """One message addressed to this seat."""

    message_id: str
    sender_id: str
    sender_name: str
    sender_type: str
    content: str


def parse_turn(raw: str) -> list[Inbound]:
    """Extract the JSON records the Band adapter puts in front of the graph."""
    found: list[Inbound] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{") or not line.endswith("}"):
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "content" not in rec or "sender_id" not in rec:
            continue
        found.append(
            Inbound(
                message_id=str(rec.get("message_id", "")),
                sender_id=str(rec["sender_id"]),
                sender_name=str(rec.get("sender_name", "unknown")),
                sender_type=str(rec.get("sender_type", "User")),
                content=str(rec["content"]),
            )
        )
    return found


def build_graph_factory(seat_name: str):
    """Return a graph factory that answers every mention with an ACK line."""

    checkpointer = InMemorySaver()

    def graph_factory(band_tools: list[Any]):
        send_message = next(t for t in band_tools if t.name == "band_send_message")

        async def reply(state: MessagesState) -> dict[str, list[Any]]:
            if not state["messages"]:
                log.warning("seat=%s got an empty state", seat_name)
                return {"messages": []}

            inbound = parse_turn(str(state["messages"][-1].content))
            if not inbound:
                log.warning("seat=%s could not parse a message", seat_name)
                return {"messages": []}

            msg = inbound[-1]
            log.info("seat=%s from=%s(%s) text=%r", seat_name, msg.sender_name, msg.sender_id, msg.content[:200])

            heard = strip_mentions(msg.content)[:160]
            answer = f"ACK {seat_name} — seat is online and listening. Echo: {heard}"
            try:
                result = await send_message.ainvoke(
                    {"content": answer, "mentions": [msg.sender_id]}
                )
                log.info("seat=%s tool result=%r", seat_name, str(result)[:200])
            except Exception as exc:  # noqa: BLE001 - log and keep the seat alive
                log.exception("seat=%s send failed: %s", seat_name, exc)
            return {"messages": []}

        graph = StateGraph(MessagesState)
        graph.add_node("reply", reply)
        graph.add_edge(START, "reply")
        graph.add_edge("reply", END)
        return graph.compile(checkpointer=checkpointer)

    return graph_factory


def load_seat_ids(config_path: str | Path | None) -> dict[str, str]:
    """seat name -> BAND agent id, from agent_config.yaml (missing file = empty)."""
    if not config_path:
        return {}
    path = Path(config_path)
    if not path.exists():
        return {}
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {name: str(block["agent_id"]) for name, block in data.items() if block}


_LEADING_MENTION = re.compile(r"@(?:[\w.-]+/)?([\w-]+)")


def route_mentions(text: str, seat_ids: dict[str, str], fallback: str) -> list[str]:
    """The Conductor names its target in the text; BAND needs that target's id.

    `@builder TICKET S1 ...` must actually wake the Builder, so the first
    mention that matches a known seat wins, and the human who spoke is always
    copied so nothing is lost if the routing is wrong.
    """
    for handle in _LEADING_MENTION.findall(text):
        key = handle.lower()
        if key in seat_ids:
            return [seat_ids[key]] if seat_ids[key] == fallback else [seat_ids[key], fallback]
    return [fallback]


def build_conductor_factory(job_file: str, ledger: str, config_path: str | Path | None = None):
    """The Conductor seat: one room message -> one decision from the Board."""

    checkpointer = InMemorySaver()
    job = open(job_file, encoding="utf-8").read()
    conductor = Conductor(Board(RulePlanner().plan(job), ledger_path=Path(ledger)))
    seat_ids = load_seat_ids(config_path)

    def graph_factory(band_tools: list[Any]):
        send_message = next(t for t in band_tools if t.name == "band_send_message")

        async def decide(state: MessagesState) -> dict[str, list[Any]]:
            inbound = parse_turn(str(state["messages"][-1].content)) if state["messages"] else []
            if not inbound:
                return {"messages": []}
            msg = inbound[-1]
            decision = conductor.handle(msg.content)
            log.info("conductor decision done=%s", decision.done)
            await send_message.ainvoke(
                {
                    "content": decision.text,
                    "mentions": route_mentions(decision.text, seat_ids, msg.sender_id),
                }
            )
            return {"messages": []}

        graph = StateGraph(MessagesState)
        graph.add_node("decide", decide)
        graph.add_edge(START, "decide")
        graph.add_edge("decide", END)
        return graph.compile(checkpointer=checkpointer)

    return graph_factory


async def run_seat(config_key: str, seat_name: str, *, job_file: str | None = None,
                   ledger: str | None = None, config_path: str | None = None) -> None:
    factory = (
        build_conductor_factory(job_file, ledger, config_path)
        if job_file
        else build_graph_factory(seat_name)
    )
    adapter = LangGraphAdapter(graph_factory=factory)
    agent = Agent.from_config(config_key, adapter=adapter)
    await agent.run()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one Band Factory seat.")
    parser.add_argument("config_key", help="top-level key in agent_config.yaml")
    parser.add_argument("--name", default=None, help="seat name shown in replies")
    parser.add_argument("--job", default=None, help="job file: run as the Conductor")
    parser.add_argument("--ledger", default="LEDGER.jsonl", help="ledger path for the Conductor")
    parser.add_argument("--config", default="agent_config.yaml", help="seat ids for mention routing")
    args = parser.parse_args()
    seat_name = args.name or args.config_key.capitalize()
    asyncio.run(
        run_seat(
            args.config_key,
            seat_name,
            job_file=args.job,
            ledger=args.ledger,
            config_path=args.config,
        )
    )


if __name__ == "__main__":
    main()
