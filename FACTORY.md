# AgentOS Factory

**A dark factory for software: a job statement goes in, a merged, tested, replayed commit history
comes out — and five BAND agents plan, build, check and report to each other in a room you can
watch while it happens.**

Built for the **Dark Factory Hackathon with BAND** (Starfield Labs, 14–21 December 2026).
Team: *AgentOS Factory*. Builder: Jarif Ur Rahim (@jarifurrahim).

| What | Where |
|---|---|
| Live room (watch the seats work) | <https://app.band.ai/rooms/0955939e-34be-4358-bfd3-de9f76d41316> |
| Room export (this repository) | [`docs/room-export/`](docs/room-export/) |
| Evidence of a full run, committed | [`docs/evidence/linkvault/`](docs/evidence/linkvault/) — transcript, ledger, gate JSON |
| Mandates for the five seats | [`mandates/`](mandates/) |
| Offline service (no network) | `Dockerfile`, `band_factory/service.py` — see [Run it](#6-run-it) |

---

## 1. The idea in one paragraph

A dark factory runs with the lights off: machines do the work and humans audit the result, not
the process. Most "agent team" demos are a chat log — no state, no gate, no way to tell a
confident claim from a finished job. This factory is built the other way round: **state first,
talk second.** A deterministic Board holds every stage, a deterministic Gatekeeper runs every
acceptance test twice (once in the stage worktree, once in a clean checkout of the same commit),
and the agents in BAND exchange four message types, each parsed and validated before anything
acts on it. If an agent lies, the message fails to parse. If a test only passes on a dirty
machine, the gate says FAIL. The room is the show; the ledger is the truth.

## 2. The seats

Five BAND Desktop seats, each with a **generic mandate** — no task, no language, no repository
is baked in. The mandate says what the seat *is*; the room decides what it *does*.

| Seat | BAND handle | Writes code? | Mandate | Job |
|---|---|---|---|---|
| Architect | `@rashik/architect` | no | [`mandates/architect.md`](mandates/architect.md) | job statement → ordered vertical slices; re-plans a blocked stage |
| Conductor | `@rashik/conductor` | no | [`mandates/conductor.md`](mandates/conductor.md) | holds the Board, dispatches one ticket at a time, merges only on PASS |
| Builder | `@rashik/builder` | yes | [`mandates/builder.md`](mandates/builder.md) | implements one ticket in one worktree, hands off with evidence |
| Verifier | `@rashik/verifier` | no | [`mandates/verifier.md`](mandates/verifier.md) | checks claim, scope, gate and the test's honesty, then rules PASS or FAIL |
| Scribe | `@rashik/scribe` | no | [`mandates/scribe.md`](mandates/scribe.md) | posts STATE after every stage and the run report at the end |

Paste a mandate into the seat's instructions field in BAND Desktop. The mandates are
deliberately short and portable: they describe the contract, not a demo.

## 3. The protocol: four messages, four parsers

Everything the seats say is one of four validated records ([`band_factory/protocol.py`](band_factory/protocol.py)).
BAND prepends every mentioned name as a chip (`@Jarif Ur Rahim @Builder …`), so the parser strips
every mention token before it reads a field — a TICKET survives delivery instead of turning into
a parse error.

```text
TICKET   S2 | goal | acceptance command -> expected result | files in scope | depends on S1
HANDOFF  S2 | commit 54c049e | changed files | commands run | gate evidence path | known gaps
VERDICT  S2: PASS | criteria checked | findings (BLOCKER/RISK/NIT) | clean-checkout result
STATE    passed / open / next / budget        (Scribe, after every stage)
```

A HANDOFF without a commit or a gate path is rejected. A VERDICT cannot carry a BLOCKER and still
be a PASS. A sloppy message cannot move the Board.

## 4. The Board

```text
PENDING -> DISPATCHED -> IMPLEMENTED -> VERIFIED -> MERGED
                ^            |            |
                |            v            v
                +------- FAILED <---- (FAIL verdict)
BLOCKED after three failed attempts -> Architect re-plans
```

[`band_factory/stages.py`](band_factory/stages.py) refuses illegal transitions, enforces the
dependency gate (S2 cannot be dispatched before S1 is merged) and appends every transition to
`LEDGER.jsonl`. [`band_factory/replay.py`](band_factory/replay.py) rebuilds the whole run from
that file alone.

## 5. The Gatekeeper — why you can trust a green room

[`band_factory/gatekeeper.py`](band_factory/gatekeeper.py) is deterministic, offline and has no
opinion. It splits the Architect's acceptance line (`pytest tests/test_slug.py -q -> 3 passed`)
into a command and an expected result, runs it in the stage worktree, then runs it again in a
fresh `git worktree add --detach <commit>` of the same commit. The JSON it writes records exit
codes, wall time, output tails and both results. **A pass that only exists on a dirty machine is
recorded as a failure, because it is one.**

## 6. Run it

### 6.1 Live in BAND (needs the network and the SDK)

```bash
uv sync --extra band
# five seats, one room; each agent's key lives in agent_config.yaml (gitignored)
uv run python -m band_factory.seats conductor --name Conductor --role conductor \
    --job jobs/linkvault.job --ledger runs/live/LEDGER.jsonl --repo ../demo-repo
uv run python -m band_factory.seats builder   --name Builder   --role builder \
    --job jobs/linkvault.job --ledger runs/live/LEDGER.jsonl --repo ../demo-repo
uv run python -m band_factory.seats verifier  --name Verifier  --role verifier \
    --job jobs/linkvault.job --ledger runs/live/LEDGER.jsonl --repo ../demo-repo
uv run python -m band_factory.seats scribe    --name Scribe    --role scribe \
    --ledger runs/live/LEDGER.jsonl
```

In the room, a human writes a request and mentions `@Conductor` (BAND requires the mention).
Any free-form request becomes a plan: the Conductor sends it to the planner, gets ordered stages,
and starts dispatching. A pre-written job file (`S1 | goal | test -> result | scope | depends`)
skips the planner.

### 6.2 Offline, in a clean container, with no outbound network

```bash
docker build -t agentos-factory .
docker run --rm --network none agentos-factory          # runs LinkVault end to end
docker run --rm --network none -p 8080:8080 agentos-factory \
    python -m band_factory.service --host 0.0.0.0 --port 8080
```

The core is standard-library Python: no pip install of the BAND SDK, no model call, no socket
out. Offline mode replaces **the model's output**, not the pipeline: it replays the file set a
live Builder produced for each stage (`examples/linkvault/stages/`, captured from the run of
12 December 2026) through the same Executor, worktrees, Gatekeeper, Verifier and merge path. The
Verifier runs on its deterministic rules; the Conductor still merges with `git merge --no-ff`.
A job whose acceptance tests differ from the recording is refused rather than faked.

The service ([`band_factory/service.py`](band_factory/service.py)) exposes the floor over HTTP on
loopback: `GET /healthz`, `GET /plan?job=…`, `POST /run {"job": "…"}`, `GET /run/<id>`, `GET /ledger`.

### 6.3 Any model, with a focus on open weights

The Executor speaks a JSON tool protocol instead of native tool calls, so **any chat model can
drive the Builder** — a hosted API, an OpenAI-compatible proxy, or an open-weight model on your
own machine:

```bash
# open weights on vLLM / Ollama / llama.cpp / LM Studio, no key, no internet
FACTORY_BACKEND=local FACTORY_MODEL=qwen2.5-coder:7b \
FACTORY_BASE_URL=http://127.0.0.1:8000/v1 \
uv run python -m band_factory.cli demo --provider local --repo ../demo-repo --job jobs/linkvault.job
```

`FACTORY_BACKEND` also accepts `openai` (any OpenAI-compatible base URL), `cohere`
(`command-a-03-2025` is an open-weight model) and `manus` (the Manus runtime proxy). Nothing in
the factory logic depends on which one is behind it.

**One seat, one model.** A room can mix backends: each seat process takes its own
`--backend`, `--model` and `--base-url`, so the Builder can run on open weights while the
Conductor, Verifier and planner run on a hosted model:

```bash
# Builder on Ollama (open weights, CPU is fine), the other seats on a hosted model
uv run python -m band_factory.seats builder --name Builder --role builder --job jobs/linkvault.job \
    --ledger runs/live/LEDGER.jsonl --repo ../demo-repo \
    --backend ollama --model qwen2.5-coder:7b --base-url http://127.0.0.1:11434/v1
```

**Small models need guard rails.** A 7B model on a plain CPU is a fair test of the floor,
and it fails in ways a frontier model does not, so the factory constrains it at three points:

- the Builder's prompt states the JSON tool protocol and the standard-library-only rule;
- local calls send `response_format: {"type": "json_object"}` (Ollama and vLLM honour it),
  so a drifting model cannot answer in prose — set `FACTORY_JSON_MODE=0` for a server that
  rejects the field;
- a reply cut off by the token limit, or a server that drops out, is reported back to the model
  and retried; after three such failures the ticket ends `BLOCKED: model backend failed` instead
  of crashing the seat or inventing a result.

Give Ollama a context window large enough for the step history: `OLLAMA_CONTEXT_LENGTH=16384`
(the default of 4096 truncates the prompt by about the tenth step of a ticket).

**Measured, not promised.** With `qwen2.5-coder:7b` on six CPU cores and no GPU, the Builder
seat merged stage S1 (slug generation) in 91 seconds, with the gate green in the worktree and in
a clean checkout; it did so in three separate runs. Stage S2 (an in-memory store) it could not
finish: the model never fixed its own import mistake, and the Executor stopped it at the step
budget. The Board recorded `BLOCKED` with the reason. Ledger, gate JSON, transcript and the
model's file are in [`docs/evidence/openweight/`](docs/evidence/openweight/).

### 6.4 The rest of the CLI

```bash
uv run python -m band_factory.cli plan jobs/linkvault.job          # rules -> stages
uv run python -m band_factory.cli plan job.md --llm --provider local --model qwen2.5-coder:7b
uv run python -m band_factory.cli gate --stage S1 \
    --acceptance "pytest -q -> 3 passed" --worktree ../wt-s1 --evidence runs/gates
uv run python -m band_factory.cli replay runs/live/LEDGER.jsonl --markdown runs/live/RUN.md
uv run python -m band_factory.cli offline --workdir runs/offline   # no network, whole factory
uv run pytest -q                                                   # 137 tests, no network
```

## 7. Why the parts are swappable

- **Planner** — `Planner` is a Protocol. `RulePlanner` reads one line per stage; `LLMPlanner`
  asks a model and validates the answer (unique ids, runnable acceptance lines, acyclic graph,
  ≤ 8 stages), retries once with the errors quoted back, then falls back to rules. A model having
  a bad day cannot break the factory floor.
- **Executor** — the Builder is any model that can emit the JSON tool protocol inside a worktree.
- **Transport** — BAND is the room, not the architecture. `seats.py` is the only file that knows
  BAND exists; everything else runs without it.

## 8. Repository map

```text
band_factory/
  protocol.py     the four message contracts: render, parse, validate
  stages.py       Board: state machine, dependency gate, ledger
  conductor.py    Conductor decisions, free-form planning entry, RulePlanner
  planner_llm.py  LLM planner with validation/retry/fallback; openai, cohere, local, manus backends
  gatekeeper.py   deterministic acceptance gate, evidence JSON, clean-checkout re-run
  worktrees.py    per-stage git worktrees, commit, --no-ff merge, discard
  executor.py     the Builder's JSON tool loop (paranoid about paths and commands)
  builder.py      one ticket -> one worktree -> one commit -> one honest HANDOFF
  verifier.py     rules first, model judgement second, never on the Builder's word
  scribe.py       STATE from the ledger
  replay.py       rebuild a run from LEDGER.jsonl
  seats.py        the BAND seat worker (the only BAND-aware file)
  dryrun.py       the room played offline: every message parsed as BAND would deliver it
  offline.py      recorded-model mode: same pipeline, no network
  service.py      the offline floor as a local HTTP service
mandates/         paste-ready, task-agnostic instructions for the five seats
jobs/             job statements (one vertical slice per line)
examples/         the LinkVault demo: tests-first base + recorded stage file sets
tests/            the suite: no network, real git repositories where it matters
docs/evidence/    a committed run: transcript, ledger, gate JSON, replay
docs/room-export/ the BAND room, exported
tools/            room export, Manus LLM bridge
Dockerfile        the offline floor in a clean container
```

## 9. What is honest about it

The Board, protocol, Gatekeeper, worktrees, planner, replay, offline floor and service are tested
and working. The five seats are live in BAND and follow their mandates; the Conductor drives the
Board from the room, and a full three-stage job has been merged in the room in 72 seconds
(`docs/evidence/linkvault/`). The free-form planner is wired to the Conductor, so a request typed
in the room becomes stages without a job file.

What this document will not claim: that every arbitrary request in the room is guaranteed to
merge. A stage whose test is impossible, or a model that cannot write the code, ends in FAILED or
BLOCKED and says so in the room — that is the factory working, not the factory breaking. The
gate, the Board and the Verifier's rules are the parts that never lie about it.

The open-weight run is the plainest example: S1 merged, S2 blocked, nothing invented
(`docs/evidence/openweight/`). A 7B model on a CPU is good at one small ticket and not good at
everything; the factory says which is which.
