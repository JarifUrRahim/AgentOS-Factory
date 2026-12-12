"""Replay tests: a real ledger written by a real Board, read back."""

from __future__ import annotations

from pathlib import Path

from band_factory.protocol import Finding, Outcome, Severity, Verdict
from band_factory.replay import load, main, markdown, rebuild
from band_factory.stages import Board, Stage


def run_demo(path: Path) -> None:
    board = Board(
        [
            Stage("S1", "Health", "pytest -q -> 1 passed", "app/"),
            Stage("S2", "Login", "pytest -q -> 2 passed", "app/auth/", depends_on=["S1"]),
        ],
        ledger_path=path,
    )
    board.dispatch("S1")
    board.handoff("S1", "aaaaaaa")
    board.verdict(Verdict("S1", Outcome.FAIL, ["x"], [Finding(Severity.BLOCKER, "no 404 test")], "yes"))
    board.dispatch("S1")
    board.handoff("S1", "bbbbbbb")
    board.verdict(Verdict("S1", Outcome.PASS, ["x"], [], "yes (bbbbbbb)"))
    board.merge("S1", "bbbbbbb")


def test_ledger_rebuilds_the_board(tmp_path: Path):
    ledger = tmp_path / "LEDGER.jsonl"
    run_demo(ledger)
    entries = load(ledger)
    assert len(entries) == 7
    board = rebuild(entries)
    assert board["S1"]["status"] == "MERGED"
    assert board["S1"]["attempts"] == 2
    assert board["S1"]["fails"] == 1
    assert board["S1"]["passes"] == 1


def test_markdown_report(tmp_path: Path):
    ledger = tmp_path / "LEDGER.jsonl"
    run_demo(ledger)
    report = markdown(load(ledger), title="Demo run")
    assert report.startswith("# Demo run")
    assert "| S1 | MERGED | 2 | 1 | 1 |" in report
    assert "- Repair rounds: 1" in report
    assert "conductor  dispatch  S1" in report


def test_cli_writes_markdown(tmp_path: Path, capsys):
    ledger = tmp_path / "LEDGER.jsonl"
    run_demo(ledger)
    out = tmp_path / "RUN.md"
    assert main([str(ledger), "--markdown", str(out)]) == 0
    assert out.exists()
    assert "S1" in capsys.readouterr().out


def test_empty_ledger_is_reported(tmp_path: Path):
    ledger = tmp_path / "empty.jsonl"
    ledger.write_text("")
    assert main([str(ledger)]) == 1
