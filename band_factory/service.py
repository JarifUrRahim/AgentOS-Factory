"""The factory as a service: one HTTP process, standard library only, no network.

Judges asked for a service that starts in a clean container with no outbound
network, so this module opens exactly one listening socket on loopback and
never dials out. Everything it does is local: plan a job, run it through the
offline floor (recorded model, real worktrees, real gates, real merges), or
read back the ledger.

    python -m band_factory.service --port 8080

    GET  /healthz                     -> {"ok": true}
    GET  /ledger                      -> the last run's ledger, line by line
    GET  /plan?job=<text>             -> the stages the rule planner produces
    POST /run  {"job": "<text>"}      -> run the job; 422 if it cannot be run offline
    GET  /run/<id>                    -> status, transcript path, board summary

A job can only be *executed* offline when a recorded file set exists for every
stage it plans (that is the definition of "no model": the model's output is on
disk). Anything else is planned, then refused with an explanation instead of a
fake success — a factory that lies about what it did is worse than one that
says no.
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from band_factory.conductor import RulePlanner
from band_factory.offline import RecordedCompleter, RecordedFiles, prepare_repo

RUNS: dict[str, dict] = {}
LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Floor:
    """Owns the demo repository and runs jobs on it, one at a time."""

    def __init__(self, root: Path, template: Path, stages: Path):
        self.root = Path(root)
        self.template = Path(template)
        self.recorded = RecordedFiles(stages)
        self.root.mkdir(parents=True, exist_ok=True)

    def plan(self, job: str) -> list:
        return RulePlanner().plan(job)

    def runnable(self, job: str) -> tuple[bool, str]:
        recorded = self.recorded.stages()
        missing = [s.id for s in self.plan(job) if s.id not in recorded]
        if missing:
            return False, (f"no recorded model output for {', '.join(missing)}; "
                           "offline mode can only replay stages whose files are on disk")
        # A recording is an answer to one question. Replaying it against a
        # different acceptance test would be a fabricated success, so refuse.
        mismatched = [s.id for s in self.plan(job)
                      if not self.recorded.explains(s.id, s.acceptance_test)]
        if mismatched:
            return False, (f"recorded output for {', '.join(mismatched)} was captured for a "
                           "different acceptance test; this job needs a live model, not a replay")
        return True, ""

    def run(self, job: str) -> dict:
        from band_factory.dryrun import DryRun

        ok, why = self.runnable(job)
        if not ok:
            return {"ok": False, "error": why}

        run_id = uuid.uuid4().hex[:8]
        work = self.root / run_id
        repo = prepare_repo(self.template, work / "repo")
        job_file = work / "job.txt"
        job_file.write_text(job, encoding="utf-8")
        run = DryRun(repo, job_file, work / "run", RecordedCompleter(self.recorded),
                     deterministic_verifier=True)
        messages = run.run()
        transcript, report = run.write()
        board = run.board.summary()
        record = {
            "ok": all(state == "MERGED" for state in board.values()),
            "id": run_id,
            "started": _now(),
            "board": board,
            "transcript": str(transcript),
            "replay": str(report),
            "ledger": str(run.ledger),
            "messages": len(messages),
        }
        with LOCK:
            RUNS[run_id] = record
        return record


def handler_for(floor: Floor):
    class Handler(BaseHTTPRequestHandler):
        server_version = "AgentOSFactory/0.1"

        def log_message(self, fmt, *args):  # keep the container's stdout readable
            return

        def _send(self, status: int, payload: dict) -> None:
            body = (json.dumps(payload, indent=2) + "\n").encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802 - http.server naming
            url = urlparse(self.path)
            if url.path == "/healthz":
                return self._send(200, {"ok": True, "service": "agentos-factory"})
            if url.path == "/plan":
                job = parse_qs(url.query).get("job", [""])[0]
                if not job.strip():
                    return self._send(400, {"error": "pass ?job=<text>"})
                stages = [s.__dict__ for s in floor.plan(job)]
                return self._send(200, {"stages": stages, "count": len(stages)})
            if url.path == "/ledger":
                with LOCK:
                    last = next(reversed(RUNS.values()), None) if RUNS else None
                if last is None:
                    return self._send(404, {"error": "no run yet"})
                path = Path(last["ledger"])
                lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
                return self._send(200, {"run": last["id"], "events": lines})
            if url.path.startswith("/run/"):
                run_id = url.path.rsplit("/", 1)[-1]
                with LOCK:
                    record = RUNS.get(run_id)
                if record is None:
                    return self._send(404, {"error": f"no run {run_id}"})
                return self._send(200, record)
            if url.path == "/":
                return self._send(200, {
                    "service": "AgentOS Factory (offline floor)",
                    "endpoints": ["GET /healthz", "GET /plan?job=", "POST /run",
                                  "GET /run/<id>", "GET /ledger"],
                    "recorded_stages": floor.recorded.stages(),
                })
            return self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if urlparse(self.path).path != "/run":
                return self._send(404, {"error": "not found"})
            length = int(self.headers.get("Content-Length") or 0)
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return self._send(400, {"error": "body must be JSON"})
            job = str(payload.get("job", "")).strip()
            if not job:
                return self._send(400, {"error": 'send {"job": "<text>"}'})
            try:
                record = floor.run(job)
            except Exception as exc:  # a broken job must not take the service down
                return self._send(500, {"error": f"{type(exc).__name__}: {exc}"})
            if not record.get("ok") and record.get("error"):
                return self._send(HTTPStatus.UNPROCESSABLE_ENTITY, record)
            return self._send(200, record)

    return Handler


def serve(port: int = 8080, *, root: Path = Path("/tmp/factory"),
          template: Path = Path("examples/linkvault/base"),
          stages: Path = Path("examples/linkvault/stages")) -> None:
    floor = Floor(root, template, stages)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler_for(floor))
    print(f"agentos-factory offline service on http://127.0.0.1:{port}", flush=True)
    httpd.serve_forever()


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="band_factory.service")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--root", default="/tmp/factory")
    parser.add_argument("--template", default="examples/linkvault/base")
    parser.add_argument("--stages", default="examples/linkvault/stages")
    args = parser.parse_args(argv)
    floor = Floor(Path(args.root), Path(args.template), Path(args.stages))
    httpd = ThreadingHTTPServer((args.host, args.port), handler_for(floor))
    print(f"agentos-factory offline service on http://{args.host}:{args.port}", flush=True)
    httpd.serve_forever()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
