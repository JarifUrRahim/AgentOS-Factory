# Open-weight Builder: what it did, and what it could not

This folder is the record of a real run of the factory with the **Builder seat on an open-weight
model** and nothing else changed. The Conductor, Verifier and planner stayed on the hosted model.

| Fact | Value |
|---|---|
| Model | `qwen2.5-coder:7b` (Q4_K_M, 4.7 GB) |
| Server | Ollama 0.40.22, `http://127.0.0.1:11434/v1`, context 16384 |
| Hardware | CPU only, 6 cores, no GPU |
| Run | 15 Dec 2026, 19:22:19 – 19:41:45 UTC |
| Job | `jobs/linkvault.job` (three stages, tests first) |

## What happened

```text
S1  dispatch 19:22:19  ->  gate green 19:23:50 (91 s)  ->  VERDICT PASS  ->  MERGED c73a686
S2  dispatch 19:24:19  ->  BLOCKED 19:41:45: budget of 24 steps exhausted
```

S1 (URL-safe slug generation) was written by the model, tested in the stage worktree **and in a
clean checkout** of the same commit (`gates/s1-attempt1.json`: 3 passed, 3 passed), reviewed by
the Verifier and merged. That stage has now merged on the open-weight Builder in three separate
runs (commits `57dc8d1`, `0481248`, `c73a686`; this folder holds the last one).

S2 (an in-memory store) did **not** merge. The model kept rewriting earlier files and never
fixed its own import mistake (`from slug import slugify` instead of `from .slug import slugify`).
The Executor stopped it at the step budget and the Conductor reported `BLOCKED` with the reason.
Nothing was committed, nothing was merged, and no test was weakened.

## Why this is the honest result

A 7B model on a CPU is a fair test of the floor, and the floor is what this repository sells:
the gate and the Board decide, not the model's confidence. The same pipeline that merged S1
here also refused S2. Earlier runs in this series were also blocked honestly:

- a model that tried `pip install slugify` was refused by the Executor and said so;
- a model that rewrote an identical file was told to read the failing test instead;
- a model whose replies drifted into prose (before `response_format: json_object`) was blocked
  after three unparseable replies;
- a model whose reply was cut at 2000 tokens is now reported as "ran out of tokens" (the budget
  is 4096, `FACTORY_MAX_TOKENS`).

The prompt and executor rules that came out of those runs are in `FACTORY.md` section 6.3.
`RUN-LOG.txt` is the unedited console log of the run.

## Files

| File | What it is |
|---|---|
| `LEDGER.jsonl` | every Board transition |
| `RUN.md` | replay of the ledger |
| `TRANSCRIPT.md` | the room as the seats saw it |
| `gates/s1-attempt1.json` | gate evidence: worktree run, clean-checkout run, commit |
| `RUN-LOG.txt` | console output of the whole run |
| `slug.py` | the file the open-weight model wrote and the gate accepted |
