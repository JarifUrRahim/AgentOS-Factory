"""Offline mode: a recorded model, the real pipeline, no sockets."""

from __future__ import annotations

import json
import subprocess
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from band_factory.cli import main
from band_factory.offline import RecordedCompleter, RecordedFiles, prepare_repo
from band_factory.service import Floor, handler_for

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "linkvault"
JOB = (EXAMPLES / "linkvault.job").read_text(encoding="utf-8")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True,
                          check=True).stdout


@pytest.fixture()
def recorded() -> RecordedFiles:
    return RecordedFiles(EXAMPLES / "stages")


def test_recorded_stages_match_the_job(recorded: RecordedFiles) -> None:
    from band_factory.conductor import RulePlanner

    stages = RulePlanner().plan(JOB)
    assert [s.id for s in stages] == recorded.stages()
    assert all(recorded.explains(s.id, s.acceptance_test) for s in stages)


def test_a_recording_is_not_replayed_for_a_different_test(recorded: RecordedFiles) -> None:
    assert not recorded.explains("S1", "python3 -m pytest -q tests/test_cli.py -> 1 passed")


def test_completer_answers_writes_then_run_then_done(recorded: RecordedFiles) -> None:
    complete = RecordedCompleter(recorded)
    prompt = ("TICKET S1\nGoal: slug\nAcceptance test: python3 -m pytest -q tests/test_slug.py"
              " -> 3 passed\n")
    first = json.loads(complete(prompt))
    assert first["tool"] == "write" and first["path"] == "app/slug.py"
    second = json.loads(complete(prompt))
    assert second["tool"] == "run"
    assert second["command"] == "python3 -m pytest -q tests/test_slug.py"
    assert json.loads(complete(prompt))["tool"] == "done"
    # a retried stage starts over instead of running past the end of the script
    assert json.loads(complete(prompt))["tool"] == "done"


def test_prepare_repo_makes_a_real_repository(tmp_path: Path) -> None:
    repo = prepare_repo(EXAMPLES / "base", tmp_path / "repo")
    assert git(repo, "log", "--oneline").strip()
    assert (repo / "tests" / "test_slug.py").is_file()


def test_offline_cli_merges_every_stage(tmp_path: Path) -> None:
    code = main(["offline", "--workdir", str(tmp_path)])
    assert code == 0
    repo = tmp_path / "repo"
    assert "merge stage/s3" in git(repo, "log", "--oneline")
    tests = subprocess.run(["python3", "-m", "pytest", "-q"], cwd=repo,
                           capture_output=True, text=True)
    assert "8 passed" in tests.stdout


def test_service_refuses_a_job_it_cannot_replay(tmp_path: Path) -> None:
    floor = Floor(tmp_path, EXAMPLES / "base", EXAMPLES / "stages")
    ok, why = floor.runnable("S1 | add a CLI | python3 -m pytest -q tests/test_cli.py -> 1 passed | app/")
    assert not ok and "different acceptance test" in why


def test_service_runs_the_recorded_job_over_http(tmp_path: Path) -> None:
    floor = Floor(tmp_path, EXAMPLES / "base", EXAMPLES / "stages")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(floor))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        with urllib.request.urlopen(f"{base}/healthz") as resp:
            assert json.load(resp)["ok"] is True
        body = json.dumps({"job": JOB}).encode()
        req = urllib.request.Request(f"{base}/run", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as resp:
            record = json.load(resp)
        assert record["ok"] is True
        assert record["board"] == {"S1": "MERGED", "S2": "MERGED", "S3": "MERGED"}
    finally:
        httpd.shutdown()
