# AgentOS Factory — submission video

**Length:** 2:23 (143 s), 1920×1080, H.264, AAC stereo, −16 LUFS target  
**Format:** data-driven motion graphics built from the repository's own files (room export, ledger, gate JSON, offline log), with a single narrator voice.  
**Required material:** the BAND room recording of the successful LinkVault run (12 Dec 2026, room `0955939e…`), recreated from the room export and labelled as such on screen.

| Scene | Time | What is on screen | What the voice covers (summary; scene 6 is verbatim) |
|---|---|---|---|
| 1 Title | 0:00–0:15 | Title, one-line pitch, three chips: 5 generic seats · 3 stages merged in 72 s · 137 tests | The factory in one breath: a job in, a merged, tested, replayable commit history out. |
| 2 The seats | 0:15–0:40 | Five rows, one per seat: what it does, whether it writes code, its mandate file | Five generic mandates. The mandate says what the seat *is*; the room decides what it *does*. |
| 3 The BAND room | 0:40–1:06 | The room rebuilt from `band-export.json`: TICKET, HANDOFF, VERDICT messages, colour-coded | The four-message protocol; every message parsed and validated before anything acts on it. |
| 4 Ledger and gate | 1:06–1:28 | `LEDGER.jsonl` (every Board transition), `gates/s1-attempt1.json`, the Board strip S1 · S2 · S3 MERGED | The gate reruns the acceptance test in a clean checkout; the ledger is the truth. |
| 5 Honest failure | 1:28–1:45 | The real blocked transcript from the open-weight runs: Builder refused `pip install`, said BLOCKED | Failure is a recorded outcome, not a hidden one. |
| 6 Open weights and offline floor | 1:45–2:11 | Builder on Ollama, CPU only; the measured run (S1 merged 91 s, S2 BLOCKED); the offline floor with no outbound network; 137 passed | “Here the Builder seat runs on an open-weight model, qwen two point five coder, seven billion parameters, on a plain CPU with no GPU. It merged the first stage in ninety-one seconds. The second it could not finish, so the Board blocked it and said why. And with no network at all, the offline floor replays recorded output through the same pipeline.” |
| 7 Close | 2:11–2:23 | Repository, room URL, mandates, evidence paths, `docker run --rm --network none`, 137 passed | Where to look and how to run it. |

## Recording checklist

- The BAND room is shown through its export, because the room UI was not recordable in this environment; the screen says so ("recreated from the room export").
- No API keys, passwords or private configuration appear.
- The runtime is under five minutes (2:23).
- The public repository URL and the room URL are on screen.

## How it was made

`/home/ubuntu/video/render.py` draws every frame from files in this repository (`docs/room-export/…`, `docs/evidence/linkvault/…`, the gate JSON, the offline log, the pytest result). Scene durations are in `timing.json`. The narration is one voice (Charon, en-US), one WAV per scene, laid on the timeline by `assemble.sh`, then muxed to H.264/AAC.
