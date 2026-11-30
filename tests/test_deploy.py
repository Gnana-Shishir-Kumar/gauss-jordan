"""Cloud deployment pieces that run without Docker: the weekly scheduler and the image's seeding rules."""

from __future__ import annotations

import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from research_agent.peptide import scheduler

UTC = timezone.utc


def test_next_run_is_the_next_slot_strictly_after_now():
    mon_6 = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)  # a Monday
    assert scheduler.next_run(mon_6) == datetime(2026, 11, 30, 7, 0, tzinfo=UTC)
    mon_7 = datetime(2026, 11, 30, 7, 0, tzinfo=UTC)
    assert scheduler.next_run(mon_7) == datetime(2026, 12, 7, 7, 0, tzinfo=UTC)  # not the same instant again
    sat = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    assert scheduler.next_run(sat, "wed", 22) == datetime(2026, 12, 9, 22, 0, tzinfo=UTC)


def test_learning_round_once_per_month():
    dec = datetime(2026, 12, 7, 7, 0, tzinfo=UTC)
    assert scheduler.learn_this_run(dec, "monthly", last_learn="2026-11")
    assert not scheduler.learn_this_run(dec, "monthly", last_learn="2026-12")
    assert not scheduler.learn_this_run(dec, "never", None)
    assert scheduler.learn_this_run(dec, "always", "2026-12")


def test_last_learn_reads_only_successful_learning_runs(tmp_path, monkeypatch):
    log = tmp_path / "schedule.log"
    log.write_text("2026-11-02T07:00Z learn=yes seconds=700 exit=0\n"
                   "2026-12-07T07:00Z learn=yes seconds=10 exit=1\n"
                   "2026-12-14T07:00Z learn=no seconds=60 exit=0\n", encoding="utf-8")
    monkeypatch.setattr(scheduler, "LOG", log)
    assert scheduler._last_learn() == "2026-11"  # the failed December round does not count


def test_command_runs_the_watcher_as_its_own_process():
    cmd = scheduler.command(True, "--discover")
    assert cmd[:3] == [sys.executable, "-m", "research_agent.peptide.watch_cli"]
    assert cmd[3:] == ["--learn", "--discover"]
    assert scheduler.command(False)[3:] == []


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_entrypoint_keeps_runtime_state_adds_new_files_refreshes_definitions(tmp_path):
    seed, data = tmp_path / "seed", tmp_path / "data"
    for p, text in {"results/peptide/cells.csv": "seed cells", "results/peptide/atlas.html": "new atlas",
                    "evals/peptide/gold.jsonl": "gold v2", "evals/peptide/lessons.json": "no lessons"}.items():
        (seed / p).parent.mkdir(parents=True, exist_ok=True)
        (seed / p).write_text(text)
    for p, text in {"results/peptide/cells.csv": "published", "evals/peptide/gold.jsonl": "gold v1",
                    "evals/peptide/lessons.json": "learned"}.items():
        (data / p).parent.mkdir(parents=True, exist_ok=True)
        (data / p).write_text(text)
    script = Path(__file__).resolve().parents[1] / "docker" / "entrypoint.sh"
    out = subprocess.run(["sh", str(script), "echo", "started"], capture_output=True, text=True, check=True,
                         env={"SEED_DIR": str(seed), "DATA_DIR": str(data), "PATH": __import__("os").environ["PATH"]})
    assert out.stdout.strip() == "started"
    assert (data / "results/peptide/cells.csv").read_text() == "published"      # runtime state kept
    assert (data / "results/peptide/atlas.html").read_text() == "new atlas"     # new file added
    assert (data / "evals/peptide/gold.jsonl").read_text() == "gold v2"         # definition refreshed
    assert (data / "evals/peptide/lessons.json").read_text() == "learned"       # learned lessons kept


def test_entrypoint_has_unix_line_endings():
    raw = (Path(__file__).resolve().parents[1] / "docker" / "entrypoint.sh").read_bytes()
    assert b"\r\n" not in raw and raw.startswith(b"#!/bin/sh")
