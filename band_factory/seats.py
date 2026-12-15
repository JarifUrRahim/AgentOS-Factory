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
from band_factory.builder import Builder
from band_factory.planner_llm import default_complete
from band_factory.protocol import (
    Handoff,
    ProtocolError,
    Ticket,
    parse_any,
    strip_mentions,
)
from band_factory.scribe import state_text
from band_factory.stages import Board
from band_factory.verifier import Verifier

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
    return {str(name).lower(): str(block["agent_id"]) for name, block in data.items() if block}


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


def is_seat(msg: "Inbound", seat_ids: dict[str, str]) -> bool:
    """True when another factory seat wrote the message, not a human."""
    return msg.sender_id in set(seat_ids.values())


def conductor_should_answer(content: str, from_seat: bool) -> bool:
    """The Conductor answers humans and any protocol line, seat or not.

    Two seats answering each other's chatter talk forever, so a seat's
    non-protocol message is dropped. A seat's protocol message (VERDICT,
    STATE, HANDOFF, TICKET) and a Builder's `STATUS` line are the only
    things that can move the Board, and they must never be dropped.
    """
    if not from_seat:
        return True
    try:
        parse_any(content)
        return True
    except ProtocolError:
        body = strip_mentions(content).strip().upper()
        return body.startswith("STATUS ")


class Seen:
    """Remember message ids: a re-delivered message must not restart the work.

    With a path, the list survives a restart, so a seat that reconnects to a
    room does not re-run work whose messages were already answered.
    """

    def __init__(self, keep: int = 300, path: Path | None = None):
        self.keep = keep
        self.path = Path(path) if path else None
        self.ids: list[str] = []
        if self.path and self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                loaded = []
            if isinstance(loaded, list):
                self.ids = [str(i) for i in loaded][-self.keep:]

    def fresh(self, message_id: str) -> bool:
        if not message_id or message_id in self.ids:
            return False
        self.ids.append(message_id)
        del self.ids[: -self.keep]
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self.ids), encoding="utf-8")
            except OSError:
                pass  # a read-only ledger directory must not kill the seat
        return True


def build_conductor_factory(job_file: str, ledger: str, config_path: str | Path | None = None,
                            repo: str | None = None):
    """The Conductor seat: one room message -> one decision from the Board."""

    checkpointer = InMemorySaver()
    job = open(job_file, encoding="utf-8").read()
    from band_factory.worktrees import Worktrees

    from band_factory.planner_llm import LLMPlanner

    conductor = Conductor(
        Board(RulePlanner().plan(job), ledger_path=Path(ledger)),
        worktrees=Worktrees(Path(repo).resolve()) if repo else None,
        planner=LLMPlanner(default_complete(), fallback=None),
    )
    seat_ids = load_seat_ids(config_path)
    seen = Seen(path=Path(ledger).parent / "seen-conductor.json")

    def graph_factory(band_tools: list[Any]):
        send_message = next(t for t in band_tools if t.name == "band_send_message")

        async def decide(state: MessagesState) -> dict[str, list[Any]]:
            inbound = parse_turn(str(state["messages"][-1].content)) if state["messages"] else []
            if not inbound:
                return {"messages": []}
            msg = inbound[-1]
            if not seen.fresh(msg.message_id):
                return {"messages": []}
            body = strip_mentions(msg.content).strip()
            command = body.upper().startswith(("RUN", "PLAN"))
            from_seat = is_seat(msg, seat_ids)
            if not conductor_should_answer(msg.content, from_seat):
                # A seat answering chatter is how two agents talk forever.
                log.info("conductor stays silent: non-protocol message from a seat")
                return {"messages": []}
            try:
                parse_any(msg.content)
                protocol = True
            except ProtocolError:
                protocol = False
            if not protocol and not command:
                # A human typed a task instead of RUN: plan it and start.
                decision = conductor.start_job(strip_mentions(msg.content))
            else:
                decision = conductor.handle(msg.content)
            log.info("conductor decision done=%s", decision.done)
            if not decision.text.strip():
                return {"messages": []}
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


def job_tickets(job_file: str | None) -> dict[str, Ticket]:
    """stage id -> Ticket, derived from the job file the Conductor planned."""
    if not job_file:
        return {}
    stages = RulePlanner().plan(open(job_file, encoding="utf-8").read())
    return {
        s.id: Ticket(s.id, 1, s.title, s.acceptance_test, f"stage/{s.id.lower()}",
                     s.files_in_scope)
        for s in stages
    }


def build_builder_factory(job_file: str, ledger: str, config_path: str | Path | None,
                          repo: str = "."):
    """TICKET -> worktree -> Executor -> commit -> gate -> HANDOFF (or STATUS)."""

    checkpointer = InMemorySaver()
    seat_ids = load_seat_ids(config_path)
    seen = Seen(path=Path(ledger).parent / "seen-builder.json")

    def graph_factory(band_tools: list[Any]):
        send_message = next(t for t in band_tools if t.name == "band_send_message")
        builder = Builder(Path(repo), default_complete(), ledger=Path(ledger),
                          evidence_dir=Path(ledger).parent / "gates")

        async def build(state: MessagesState) -> dict[str, list[Any]]:
            inbound = parse_turn(str(state["messages"][-1].content)) if state["messages"] else []
            if not inbound:
                return {"messages": []}
            msg = inbound[-1]
            if not seen.fresh(msg.message_id):
                return {"messages": []}
            try:
                ticket = Ticket.parse(msg.content)
            except ProtocolError as exc:
                # Silence, not an error: an error reply is what starts a loop.
                log.info("builder stays silent: %s", exc)
                return {"messages": []}
            try:
                outcome = await asyncio.to_thread(builder.run_ticket, ticket)
            except Exception as exc:  # noqa: BLE001 - a dead stage must say so
                # A model outage or a broken tool is a STATUS, not a silence:
                # the room has to see why the stage stopped.
                log.exception("builder stage=%s crashed", ticket.stage)
                text = (
                    f"@conductor STATUS {ticket.stage}: BLOCKED by the Builder's runtime "
                    f"({type(exc).__name__}: {str(exc)[:200]}). Nothing was merged; "
                    "re-dispatch the stage when the backend is healthy."
                )
                await send_message.ainvoke({
                    "content": text,
                    "mentions": route_mentions(text, seat_ids, msg.sender_id),
                })
                return {"messages": []}
            text = outcome.handoff_text()
            log.info("builder stage=%s committed=%s green=%s", ticket.stage,
                     outcome.committed, outcome.green)
            await send_message.ainvoke({
                "content": text,
                "mentions": route_mentions(text, seat_ids, msg.sender_id),
            })
            return {"messages": []}

        graph = StateGraph(MessagesState)
        graph.add_node("build", build)
        graph.add_edge(START, "build")
        graph.add_edge("build", END)
        return graph.compile(checkpointer=checkpointer)

    return graph_factory


def build_verifier_factory(job_file: str, ledger: str, config_path: str | Path | None,
                           repo: str = "."):
    """HANDOFF -> evidence + diff + judgement -> VERDICT (Builder cc'd on FAIL)."""

    checkpointer = InMemorySaver()
    seat_ids = load_seat_ids(config_path)
    tickets = job_tickets(job_file)
    seen = Seen(path=Path(ledger).parent / "seen-verifier.json")

    def graph_factory(band_tools: list[Any]):
        send_message = next(t for t in band_tools if t.name == "band_send_message")
        verifier = Verifier(Path(repo), default_complete(), ledger=Path(ledger))

        async def review(state: MessagesState) -> dict[str, list[Any]]:
            inbound = parse_turn(str(state["messages"][-1].content)) if state["messages"] else []
            if not inbound:
                return {"messages": []}
            msg = inbound[-1]
            if not seen.fresh(msg.message_id):
                return {"messages": []}
            try:
                handoff = Handoff.parse(msg.content)
            except ProtocolError as exc:
                log.info("verifier stays silent: %s", exc)
                return {"messages": []}
            result = await asyncio.to_thread(
                verifier.review, handoff, tickets.get(handoff.stage)
            )
            text = result.text()
            log.info("verifier stage=%s outcome=%s", handoff.stage,
                     result.verdict.outcome.value)
            mentions = route_mentions(text, seat_ids, msg.sender_id)
            if result.verdict.outcome.value == "FAIL" and "builder" in seat_ids:
                mentions = list(dict.fromkeys([*mentions, seat_ids["builder"]]))
            await send_message.ainvoke({"content": text, "mentions": mentions})
            return {"messages": []}

        graph = StateGraph(MessagesState)
        graph.add_node("review", review)
        graph.add_edge(START, "review")
        graph.add_edge("review", END)
        return graph.compile(checkpointer=checkpointer)

    return graph_factory


def build_scribe_factory(ledger: str, config_path: str | Path | None):
    """Any room message -> a STATE rebuilt from LEDGER.jsonl, never from claims."""

    checkpointer = InMemorySaver()
    seat_ids = load_seat_ids(config_path)
    seen = Seen(path=Path(ledger).parent / "seen-scribe.json")

    def graph_factory(band_tools: list[Any]):
        send_message = next(t for t in band_tools if t.name == "band_send_message")

        async def summarise(state: MessagesState) -> dict[str, list[Any]]:
            inbound = parse_turn(str(state["messages"][-1].content)) if state["messages"] else []
            if not inbound:
                return {"messages": []}
            msg = inbound[-1]
            if not seen.fresh(msg.message_id) or is_seat(msg, seat_ids):
                return {"messages": []}
            text = state_text(Path(ledger))
            await send_message.ainvoke({
                "content": text,
                "mentions": route_mentions(text, seat_ids, msg.sender_id),
            })
            return {"messages": []}

        graph = StateGraph(MessagesState)
        graph.add_node("summarise", summarise)
        graph.add_edge(START, "summarise")
        graph.add_edge("summarise", END)
        return graph.compile(checkpointer=checkpointer)

    return graph_factory


ROLES = ("echo", "conductor", "builder", "verifier", "scribe")


async def run_seat(config_key: str, seat_name: str, *, role: str = "echo",
                   job_file: str | None = None, ledger: str = "LEDGER.jsonl",
                   config_path: str | None = None, repo: str = ".") -> None:
    if role == "conductor":
        factory = build_conductor_factory(job_file, ledger, config_path,
                                          repo if repo != "." else None)
    elif role == "builder":
        factory = build_builder_factory(job_file, ledger, config_path, repo)
    elif role == "verifier":
        factory = build_verifier_factory(job_file, ledger, config_path, repo)
    elif role == "scribe":
        factory = build_scribe_factory(ledger, config_path)
    else:
        factory = build_graph_factory(seat_name)
    adapter = LangGraphAdapter(graph_factory=factory)
    agent = Agent.from_config(config_key, adapter=adapter)
    await agent.run()


def apply_backend(backend: str | None, model: str | None, base_url: str | None,
                  env: dict[str, str] | None = None) -> None:
    """Pin one seat to one model backend, so different seats in the same room
    can run on different models — e.g. the Builder on open weights and the
    Conductor on a hosted model."""
    import os

    env = os.environ if env is None else env
    if backend:
        env["FACTORY_BACKEND"] = backend
    if model:
        env["FACTORY_MODEL"] = model
    if base_url:
        env["FACTORY_BASE_URL"] = base_url


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one Band Factory seat.")
    parser.add_argument("config_key", help="top-level key in agent_config.yaml")
    parser.add_argument("--name", default=None, help="seat name shown in replies")
    parser.add_argument("--job", default=None, help="job file: run as the Conductor")
    parser.add_argument("--ledger", default="LEDGER.jsonl", help="ledger path for the Conductor")
    parser.add_argument("--config", default="agent_config.yaml", help="seat ids for mention routing")
    parser.add_argument("--role", choices=ROLES, default=None,
                        help="seat role (default: conductor when --job is given, else echo)")
    parser.add_argument("--repo", default=".", help="repository the Builder/Verifier work on")
    parser.add_argument("--backend", default=None,
                        help="model backend for THIS seat only: local|vllm|ollama|openai|cohere|manus")
    parser.add_argument("--model", default=None, help="model name for this seat's backend")
    parser.add_argument("--base-url", default=None,
                        help="OpenAI-compatible URL for this seat (e.g. http://127.0.0.1:11434/v1)")
    args = parser.parse_args()
    apply_backend(args.backend, args.model, args.base_url)
    seat_name = args.name or args.config_key.capitalize()
    role = args.role or ("conductor" if args.job else "echo")
    if role in ("conductor", "builder", "verifier") and not args.job:
        parser.error(f"role {role} needs --job")
    asyncio.run(
        run_seat(
            args.config_key,
            seat_name,
            role=role,
            job_file=args.job,
            ledger=args.ledger,
            config_path=args.config,
            repo=args.repo,
        )
    )


if __name__ == "__main__":
    main()
