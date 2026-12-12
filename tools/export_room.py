"""Export a BAND room to a committed artefact: JSONL, JSON and Markdown.

The hackathon asks for the export of the BAND Desktop room in the public
repository. A screenshot is not an export; this is the room's own message log,
pulled with a seat's API key (an agent can read the rooms it belongs to) and
written in three shapes:

    docs/room-export/<room>/messages.jsonl   one raw message per line
    docs/room-export/<room>/messages.json    the same, as an array
    docs/room-export/<room>/TRANSCRIPT.md    who said what, in order

    python tools/export_room.py <room-id> [<room-id> ...] \
        --config agent_config.yaml --out docs/room-export

The export is read-only: it never posts, never reacts, never marks messages.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOM_URL = "https://app.band.ai/rooms/{room}"


def _plain(obj):
    """SDK models -> JSON-safe values, without guessing at their internals."""
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    if hasattr(obj, "model_dump"):
        return _plain(obj.model_dump())
    if hasattr(obj, "__dict__") and not isinstance(obj, type):
        return {k: _plain(v) for k, v in vars(obj).items() if not k.startswith("_")}
    return obj if isinstance(obj, (str, int, float, bool, type(None))) else str(obj)


def _sender(message: dict) -> str:
    for key in ("sender_name", "agent_name", "author_name", "sender_handle"):
        if message.get(key):
            return str(message[key])
    sender = message.get("sender") or message.get("author") or {}
    if isinstance(sender, dict):
        return str(sender.get("name") or sender.get("handle") or sender.get("id") or "unknown")
    return str(sender or "unknown")


def _text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        for key in ("text", "body", "markdown"):
            if content.get(key):
                return str(content[key])
        if isinstance(content.get("parts"), list):
            return "\n".join(str(p.get("text", p)) for p in content["parts"])
    return str(message.get("text") or "")


def transcript_markdown(room: str, messages: list[dict]) -> str:
    lines = [
        f"# BAND room export — `{room}`",
        "",
        f"Room: <{ROOM_URL.format(room=room)}>  ",
        f"Messages: {len(messages)}  ",
        f"Exported: {datetime.now(timezone.utc).isoformat(timespec='seconds')}  ",
        "Source: BAND message log, read-only (the raw JSON is beside this file).",
        "",
    ]
    for i, message in enumerate(messages, 1):
        ts = message.get("created_at") or message.get("ts") or ""
        lines += [f"**{i}. {_sender(message)}** · {ts}", "", "```text", _text(message).strip(), "```", ""]
    return "\n".join(lines)


async def export(room: str, config: Path, out: Path, human_key: str | None = None) -> int:
    """Export one room.

    A *human* API key (BAND Desktop -> Settings -> API keys) can read the whole
    room through the human endpoints — that is the full transcript. An agent key
    can only read that agent's own inbox, so it is the fallback, clearly labelled.
    """
    from band_rest import AsyncRestClient

    human = bool(human_key)
    if not human:
        cfg = yaml.safe_load(config.read_text(encoding="utf-8"))
        human_key = next((block["api_key"] for block in cfg.values()
                          if isinstance(block, dict) and block.get("api_key")), None)
    client = AsyncRestClient(api_key=human_key)
    messages: list[dict] = []
    page = 1
    while page <= 50:  # a hard stop: an export never loops forever
        if human:
            response = await client.human_api_messages.list_my_chat_messages(
                chat_id=room, page=page, page_size=100
            )
        else:
            response = await client.agent_api_messages.list_agent_messages(
                chat_id=room, status="all", sort_order="asc", page=page, page_size=100
            )
        items = _plain(response)
        batch = items if isinstance(items, list) else (
            items.get("messages") or items.get("data") or items.get("items") or [])
        if not batch:
            break
        messages.extend(batch)
        if len(batch) < 100:
            break
        page += 1

    target = out / room
    target.mkdir(parents=True, exist_ok=True)
    (target / "messages.json").write_text(json.dumps(messages, indent=1) + "\n", encoding="utf-8")
    (target / "messages.jsonl").write_text(
        "".join(json.dumps(m) + "\n" for m in messages), encoding="utf-8")
    (target / "TRANSCRIPT.md").write_text(transcript_markdown(room, messages), encoding="utf-8")
    source = "human key: full room" if human else "agent key: that agent's inbox only"
    print(f"{room}: {len(messages)} messages ({source}) -> {target}")
    return len(messages)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="export_room")
    parser.add_argument("rooms", nargs="+")
    parser.add_argument("--config", default="agent_config.yaml")
    parser.add_argument("--out", default="docs/room-export")
    parser.add_argument("--human-key", default=None,
                        help="BAND Desktop API key: exports the whole room, not one inbox")
    args = parser.parse_args(argv)
    for room in args.rooms:
        asyncio.run(export(room, Path(args.config), Path(args.out), args.human_key))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
