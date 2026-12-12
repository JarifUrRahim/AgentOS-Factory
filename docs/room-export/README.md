# BAND room export

The hackathon asks for the export of the BAND Desktop room, next to the mandates and this
document. A room is evidence only if it is the room's own log, not a screenshot, so this folder
holds the message log as data:

```text
<room-id>/messages.jsonl   one raw message per line (the canonical export)
<room-id>/messages.json    the same, as an array
<room-id>/TRANSCRIPT.md    who said what, in order, with timestamps
```

Regenerate it at any time:

```bash
uv run python tools/export_room.py <room-id> --human-key <BAND Desktop API key>
```

A **human** API key (BAND Desktop → Settings → API keys) reads the whole room. An agent key can
only read that agent's inbox, so the tool says which one it used in its output line — an inbox
dump is never presented as a room export.

## The room

`0955939e-34be-4358-bfd3-de9f76d41316` — <https://app.band.ai/rooms/0955939e-34be-4358-bfd3-de9f76d41316>

This is the live room where the five seats worked the LinkVault job on 12 December 2026: the
human request, the Conductor's tickets, the Builder's handoffs, the Verifier's verdicts and the
Scribe's state reports. The committed run in [`../evidence/linkvault/`](../evidence/linkvault/)
is the same run, from the factory's own ledger — two independent records of one event.
