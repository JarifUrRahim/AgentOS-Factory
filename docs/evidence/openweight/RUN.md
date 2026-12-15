# Factory dry run (ledger replay)

- Stages: 2
- Merged: 1 (S1)
- Repair rounds: 0
- Ledger events: 10

| Stage | Status | Attempts | Passes | Fails |
|---|---|---|---|---|
| S1 | MERGED | 1 | 1 | 0 |
| S2 | DISPATCHED | 1 | 0 | 0 |

## Timeline

```
2026-12-15T19:22:19Z  conductor  dispatch  S1  (attempt=1)
2026-12-15T19:22:19Z  builder    start     S1  (attempt=1, worktree=/tmp/wt-s1)
2026-12-15T19:23:50Z  builder    handoff   S1  (commit=297180ff5ed0dee911dcefb30d122048aeee338b, gate_passed=True, gate=/tmp/ow-run/gates/s1-attempt1.json)
2026-12-15T19:24:19Z  verifier   review    S1  (outcome=PASS, findings=['[RISK] The current implementation uses a fixed length of 6 for the slug. This may not be sufficient for all use cases, as it could lead to collisions or not being long enough for certain requirements.', '[NIT] The code could be improved by adding type hints to the functions for better readability and maintainability.'])
2026-12-15T19:24:19Z  builder    handoff-observed S1  (source=verdict)
2026-12-15T19:24:19Z  verifier   verdict   S1  (outcome=PASS)
2026-12-15T19:24:19Z  conductor  merge     S1  (commit=c73a686)
2026-12-15T19:24:19Z  conductor  dispatch  S2  (attempt=1)
2026-12-15T19:24:19Z  builder    start     S2  (attempt=1, worktree=/tmp/wt-s2)
2026-12-15T19:41:45Z  builder    blocked   S2  (reason=BLOCKED: budget of 24 steps exhausted, steps=24)
```
