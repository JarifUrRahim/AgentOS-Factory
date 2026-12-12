# AgentOS Factory

A dark factory for software: a job statement goes in, a merged, tested, replayed commit history
comes out, and five agents talk to each other in a BAND room the whole time so a human can watch
every decision.

Built for the **Dark Factory Hackathon with BAND** (Starfield Labs, 14–21 December 2026).

## The idea in one paragraph

A dark factory is a factory that runs with the lights off — machines doing the work, humans
auditing the result rather than supervising the process. Most "agent team" demos are a chat log
with no state, no gates and no way to tell a confident claim from a finished job. This factory is
built the other way round: **state first, talk second**. A deterministic Board holds every stage,
a deterministic Gatekeeper runs every acceptance test twice (worktree and clean checkout), and the
agents in the BAND room only exchange four message types, each of which is parsed and validated
before anything acts on it. If an agent lies, the message fails to parse. If a test only passes on
a dirty machine, the gate says FAIL. The room is the show; the ledger is the truth.

## The seats

| Seat | BAND handle | Writes code? | Job |
|---|---|---|---|
| Architect | `@rashik/architect` | no | job statement → ordered vertical slices, re-plans a blocked stage |
| Conductor | `@rashik/conductor` | no | holds the Board; dispatches one ticket at a time, merges only on a PASS |
| Builder | `@rashik/builder` | yes | implements one ticket in one worktree, hands off with evidence |
| Verifier | `@rashik/verifier` | no | checks the claim, the scope, the gate, the test's honesty, then rules PASS or FAIL |
| Scribe | `@rashik/scribe` | no | posts the STATE after every stage and the run report at the end |

Mandates for each seat are in [`mandates/`](mandates/) — paste them into the agent's instructions
on BAND and the seat behaves as described.

## The four messages

```
TICKET   Conductor -> Builder     one stage, one attempt, acceptance test, files in scope, budget
HANDOFF  Builder   -> Verifier    commit, what changed, pasted command output, gate JSON, gaps
VERDICT  Verifier  -> Conductor   PASS/FAIL, criteria check, [BLOCKER]/[RISK]/[NIT] findings
STATE    Scribe    -> room        passed, open risks, next, budget used
```

Every format is rendered and parsed in `band_factory/protocol.py`, and the parser is strict on
purpose: a FAIL without a `[BLOCKER]` is rejected, a PASS that carries one is rejected, a HANDOFF
without pasted output or without a gate path is rejected. A sloppy message cannot move the Board.

## The Board

```
PENDING -> DISPATCHED -> IMPLEMENTED -> VERIFIED -> MERGED
                ^            |            |
                |            v            v
                +------- FAILED <---- (FAIL verdict)

BLOCKED  after three failed attempts -> Architect re-plans
```

`band_factory/stages.py` refuses illegal transitions, enforces the dependency gate (S2 cannot be
dispatched before S1 is merged) and appends every transition to `LEDGER.jsonl`.

## The Gatekeeper

`band_factory/gatekeeper.py` is the part that makes the factory trustworthy: it is deterministic,
offline, and it has no opinion. It splits the Architect's acceptance line
(`pytest tests/test_health.py -q -> 2 passed`) into a command and an expected result, runs the
command in the stage worktree, then runs it again in a fresh `git worktree add --detach <commit>`
of the same commit. The JSON it writes records exit codes, wall time, the output tail and both
results. A dirty-only pass is recorded as a failure, because it is one.

## Running it

```bash
uv sync

# 1. plan a job (deterministic rules, or an LLM)
uv run python -m band_factory.cli plan jobs/demo.job
uv run python -m band_factory.cli plan job.md --llm --provider cohere --model command-a-03-2025

# 2. run a seat in a BAND room
uv run python -m band_factory.seats conductor --name Conductor \
    --job jobs/demo.job --ledger runs/demo/LEDGER.jsonl

# 3. gate a stage by hand
uv run python -m band_factory.cli gate --stage S1 \
    --acceptance "pytest tests/test_health.py -q -> 2 passed" \
    --worktree ../wt-s1 --evidence runs/demo/gates

# 4. replay the run from the ledger
uv run python -m band_factory.cli replay runs/demo/LEDGER.jsonl --markdown runs/demo/RUN.md

# 5. tests
uv run pytest -q
```

Credentials live in `agent_config.yaml` (gitignored): one block per seat with `agent_id` and
`api_key`, created at <https://app.band.ai/agents/create>.

## Why the parts are swappable

- **Planner**: `Planner` is a Protocol. `RulePlanner` reads one line per stage; `LLMPlanner`
  asks a model and validates the answer (unique ids, runnable acceptance lines, acyclic graph,
  ≤ 8 stages), retries once with the errors quoted back, then falls back to rules. An LLM that
  has a bad day cannot break the factory floor.
- **Executor**: the Builder is any agent that can run a shell in a worktree. Today a BAND seat
  with a mandate; tomorrow a container, or AgentOS's own runtime.
- **Transport**: BAND is the room, not the architecture. `seats.py` is the only file that knows
  BAND exists.

## Repository map

```
band_factory/
  protocol.py     the four message contracts, render + parse + validate
  stages.py       Board: state machine, dependency gate, ledger
  conductor.py    Conductor decisions + RulePlanner
  planner_llm.py  LLM planner with validation, retry and fallback
  gatekeeper.py   deterministic acceptance gate + evidence JSON
  worktrees.py    per-stage git worktrees, commit, --no-ff merge, discard
  replay.py       rebuild a run from LEDGER.jsonl
  seats.py        BAND seat worker (echo role, conductor role)
  cli.py          plan / gate / replay from a terminal
mandates/         paste-ready instructions for each BAND agent
jobs/             job statements (one vertical slice per line)
tests/            64 tests, no network, real git repositories where it matters
```

## What is honest about it

The Board, the protocol, the gatekeeper, the worktrees, the planner and the replay are tested and
working. The Builder and Verifier seats are live in BAND and follow their mandates; the Conductor
drives the Board from the room. What is not finished yet is the fully autonomous loop — a Builder
that runs for 25 minutes unattended and a Verifier that reads the diff itself — and this document
says so rather than implying otherwise.
