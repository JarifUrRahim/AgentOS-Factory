# Factory dry run (ledger replay)

- Stages: 3
- Merged: 3 (S1, S2, S3)
- Repair rounds: 0
- Ledger events: 21

| Stage | Status | Attempts | Passes | Fails |
|---|---|---|---|---|
| S1 | MERGED | 1 | 2 | 0 |
| S2 | MERGED | 1 | 2 | 0 |
| S3 | MERGED | 1 | 2 | 0 |

## Timeline

```
2026-12-12T11:14:48Z  conductor  dispatch  S1  (attempt=1)
2026-12-12T11:14:48Z  builder    start     S1  (attempt=1, worktree=/home/ubuntu/wt-s1)
2026-12-12T11:15:00Z  builder    handoff   S1  (commit=9b0942ce4e0612554fc8b7160f351c92882d65b4, gate_passed=True, gate=/home/ubuntu/agentos-factory/runs/linkvault/gates/s1-attempt1.json)
2026-12-12T11:15:02Z  verifier   verdict   S1  (outcome=PASS, findings=['[RISK] generate() does not validate its length argument; zero or negative values return an empty slug, which is_valid() rejects.'])
2026-12-12T11:15:02Z  builder    handoff-observed S1  (source=verdict)
2026-12-12T11:15:02Z  verifier   verdict   S1  (outcome=PASS)
2026-12-12T11:15:02Z  conductor  merge     S1  (commit=fd8a9b0)
2026-12-12T11:15:02Z  conductor  dispatch  S2  (attempt=1)
2026-12-12T11:15:02Z  builder    start     S2  (attempt=1, worktree=/home/ubuntu/wt-s2)
2026-12-12T11:15:15Z  builder    handoff   S2  (commit=0f4edca8cd89e7ec109d63fcb1214e9a38537eb2, gate_passed=True, gate=/home/ubuntu/agentos-factory/runs/linkvault/gates/s2-attempt1.json)
2026-12-12T11:15:17Z  verifier   verdict   S2  (outcome=PASS, findings=['[RISK] add() can loop indefinitely if the slugger never produces an unused slug.'])
2026-12-12T11:15:17Z  builder    handoff-observed S2  (source=verdict)
2026-12-12T11:15:17Z  verifier   verdict   S2  (outcome=PASS)
2026-12-12T11:15:17Z  conductor  merge     S2  (commit=83b11f6)
2026-12-12T11:15:17Z  conductor  dispatch  S3  (attempt=1)
2026-12-12T11:15:17Z  builder    start     S3  (attempt=1, worktree=/home/ubuntu/wt-s3)
2026-12-12T11:15:32Z  builder    handoff   S3  (commit=476c068c04717fe814ed792e174a4b2bb2d5f340, gate_passed=True, gate=/home/ubuntu/agentos-factory/runs/linkvault/gates/s3-attempt1.json)
2026-12-12T11:15:35Z  verifier   verdict   S3  (outcome=PASS, findings=[])
2026-12-12T11:15:35Z  builder    handoff-observed S3  (source=verdict)
2026-12-12T11:15:35Z  verifier   verdict   S3  (outcome=PASS)
2026-12-12T11:15:35Z  conductor  merge     S3  (commit=282891f)
```
