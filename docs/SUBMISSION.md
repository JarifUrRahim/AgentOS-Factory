# AgentOS Factory — hackathon submission

## Project

**AgentOS Factory** is a watchable dark factory for software. A human gives the BAND room a job statement. Five generic seats turn it into ordered work, implement one ticket at a time, verify each commit in a clean checkout, and merge only after a passing gate.

The system is built around one rule: the room is the show; the ledger is the truth.

## Team

- **Team:** AgentOS Factory
- **Builder:** Jarif Ur Rahim
- **BAND room:** https://app.band.ai/rooms/0955939e-34be-4358-bfd3-de9f76d41316
- **Public repository:** https://github.com/JarifUrRahim/AgentOS-Factory

## What the judges can inspect

The repository contains five task-agnostic seat mandates:

- Architect: turns any job statement into ordered vertical slices.
- Conductor: owns the Board and dispatches one ticket at a time.
- Builder: implements one ticket in one git worktree.
- Verifier: checks scope, evidence, tests and a clean checkout.
- Scribe: reports state from the ledger.

The BAND agent descriptions link back to the corresponding mandate files. The room export is stored under [`docs/room-export/`](room-export/). The committed LinkVault run is under [`docs/evidence/linkvault/`](evidence/linkvault/).

## Demonstrated run

The committed LinkVault run completed three dependent stages in BAND. Each stage produced a commit, gate evidence and a verifier verdict before the Conductor merged it. The repository includes:

- the room transcript;
- the factory ledger;
- three gate JSON files;
- a replayable run report;
- the final merged commit history.

The room is also able to report failure honestly. A missing commit, a missing gate, a scope violation or a blocked model run does not become a green result. The Conductor leaves the stage failed or blocked and reports why.

## Open-weight model focus

The Builder uses a JSON tool protocol rather than a provider-specific tool API. The planner and Builder can run through an OpenAI-compatible local endpoint, vLLM, Ollama, llama.cpp or LM Studio. The same factory logic also supports hosted compatible endpoints and the Manus runtime bridge. The core pipeline does not depend on one model vendor.

The offline floor runs with `--network none`. It replays recorded Builder outputs through the same worktree, gate, verifier and merge path. It provides a deterministic judgeable baseline when no model or outbound network is available.

## Clean-container command

```bash
docker build -t agentos-factory .
docker run --rm --network none agentos-factory
```

The local HTTP service is available with:

```bash
docker run --rm --network none -p 8080:8080 agentos-factory \
  python -m band_factory.service --host 0.0.0.0 --port 8080
```

## Why this is a dark factory

The system does not ask judges to trust agent prose. It makes progress observable through BAND and makes truth recoverable from deterministic state. The Board rejects illegal transitions. The Gatekeeper reruns acceptance tests in a clean checkout. The Verifier checks the Builder's claim independently. The ledger can replay the run after the room is closed.

## Limit stated plainly

The factory accepts arbitrary job statements and plans them when the model can produce a valid plan. It cannot guarantee that every arbitrary request is implementable. When a request or model fails, the system records `FAILED` or `BLOCKED` instead of fabricating success.
