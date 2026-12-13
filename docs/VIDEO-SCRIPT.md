# AgentOS Factory — submission video script

**Target length:** 4 minutes 30 seconds maximum  
**Format:** 16:9 screen recording with voice-over  
**Required live material:** include the BAND room recording from the successful LinkVault run.

## 0:00–0:20 — Opening

**Picture:** Title card, then the public GitHub repository.

**Voice-over:**

“AgentOS Factory is a watchable dark factory for software. A job enters through a BAND room. Five generic seats plan, build, verify and report. The room is the show; the ledger is the truth.”

## 0:20–0:55 — The five seats

**Picture:** Open the repository `FACTORY.md`, then the `mandates/` directory. Briefly show the five BAND agent descriptions.

**Voice-over:**

“The seats are task-agnostic. Architect creates ordered vertical slices. Conductor owns the Board. Builder writes code in an isolated worktree. Verifier checks the commit and reruns the acceptance test in a clean checkout. Scribe reports state from the ledger.”

## 0:55–1:20 — Send a job through BAND

**Picture:** Start the recording of the successful BAND room. Show the human request and the Conductor mention. Keep the room visible long enough for the first ticket to appear.

**Voice-over:**

“A human request becomes a plan in the room. BAND is the visible transport. The factory logic remains independent of BAND, so the same floor can run locally or in a clean container.”

## 1:20–2:25 — One stage from ticket to merge

**Picture:** Follow S1 in the room: Conductor dispatch, Builder handoff, Verifier PASS, Conductor merge. Zoom only enough to keep the protocol readable.

**Voice-over:**

“Each stage follows one protocol. The Conductor dispatches one ticket. The Builder changes only the ticket scope, runs the acceptance command and records a commit. The Verifier checks the changed files, the gate evidence and a clean checkout. Only a PASS can move the Board to MERGED.”

## 2:25–3:05 — Three dependent stages and replay

**Picture:** Show S2 and S3 completing in the room. Cut to `docs/evidence/linkvault/LEDGER.jsonl`, `RUN.md` and the three gate JSON files. Show the final git log.

**Voice-over:**

“The demonstration contains three dependent stages. S2 waits for S1. S3 waits for S2. The ledger records every transition, and the run can be replayed without trusting the chat history.”

## 3:05–3:35 — Honest failure behavior

**Picture:** Show the verifier findings or a failed gate from the evidence. Then show the Board and the `FAILED` or `BLOCKED` path in `FACTORY.md`.

**Voice-over:**

“The factory does not turn a confident message into a green result. Missing evidence, a scope violation or an uncommitted change produces a failed or blocked stage. This is a deliberate property of the system.”

## 3:35–4:05 — Open-weight and offline operation

**Picture:** Show the open-weight configuration in `FACTORY.md`, then the Dockerfile and terminal commands.

**Voice-over:**

“The Builder speaks a JSON tool protocol. It can use an OpenAI-compatible local endpoint, vLLM, Ollama, llama.cpp or LM Studio. The offline floor runs with outbound networking disabled and replays recorded model outputs through the same pipeline.”

## 4:05–4:30 — Close

**Picture:** Return to the BAND room, then the repository URL and the final test result `128 passed`.

**Voice-over:**

“AgentOS Factory makes agent coordination observable and its result auditable. Watch the room, inspect the commits, replay the ledger and run the floor in a clean container. Repository: github.com/JarifUrRahim/AgentOS-Factory.”

## Recording checklist

- Keep the BAND room recording visible for at least the ticket, handoff, verdict and merge sequence.
- Do not show API keys, passwords or private configuration files.
- Keep the final runtime under five minutes.
- Show the public repository URL and the room URL on screen.
- Export the final MP4 as H.264 with clear voice-over and readable screen text.
