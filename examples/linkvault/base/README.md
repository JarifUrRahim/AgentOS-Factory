# LinkVault

A tiny URL shortener core, used as the **reference target repository** for the
AgentOS Factory demo: the tests are written first, the factory's Builder
implements them stage by stage, and every stage must pass its gate on a clean
checkout before the Conductor merges it.

    python3 -m pytest -q

Stages (see `jobs/linkvault.job`):

1. **S1** — `app/slug.py`: URL-safe slug generation
2. **S2** — `app/store.py`: an in-memory store with collision handling
3. **S3** — expiry and pruning on the same store
