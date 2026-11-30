"""peptide-scheduler: run the watcher on a weekly schedule inside a long-running container.

  WATCH_DAY       weekday to run, mon..sun (default mon)
  WATCH_HOUR      hour in UTC, 0-23 (default 7)
  WATCH_LEARN     "monthly" (default: a learning round on the first run of each month), "never" or "always"
  WATCH_EXTRA     extra peptide-watch arguments, e.g. "--discover"

  uv run peptide-scheduler            # loop forever: sleep until the next slot, run, repeat
  uv run peptide-scheduler --once     # run one watch now (same flags the schedule would use) and exit
  uv run peptide-scheduler --next     # print when the next run would be, and exit

Each run is a separate peptide-watch process, so one failed run never stops the schedule. Its report is the usual
results/peptide/watch/latest.md; the scheduler also appends one line per run to results/peptide/watch/schedule.log.
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
LOG = Path("results/peptide/watch/schedule.log")


def next_run(now: datetime, day: str = "mon", hour: int = 7) -> datetime:
    """The next slot strictly after `now` (UTC) on weekday `day` at `hour`:00."""
    target = DAYS.index(day.lower()[:3])
    slot = now.replace(hour=hour, minute=0, second=0, microsecond=0) + timedelta(days=(target - now.weekday()) % 7)
    return slot if slot > now else slot + timedelta(days=7)


def learn_this_run(when: datetime, policy: str = "monthly", last_learn: str | None = None) -> bool:
    """Monthly: learn on the first run in a calendar month that has not had a learning round yet."""
    if policy == "always":
        return True
    if policy == "never":
        return False
    return last_learn != when.strftime("%Y-%m")


def _last_learn() -> str | None:
    if not LOG.is_file():
        return None
    for line in reversed(LOG.read_text(encoding="utf-8").splitlines()):
        if " learn=yes " in line and " exit=0" in line:
            return line[:7]
    return None


def command(learn: bool, extra: str = "") -> list[str]:
    return [sys.executable, "-m", "research_agent.peptide.watch_cli"] + (["--learn"] if learn else []) + \
        shlex.split(extra)


def run_once(now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    learn = learn_this_run(now, os.environ.get("WATCH_LEARN", "monthly"), _last_learn())
    cmd = command(learn, os.environ.get("WATCH_EXTRA", ""))
    print(f"[scheduler] {now:%Y-%m-%dT%H:%MZ} running: {' '.join(cmd[2:])}", flush=True)
    t0 = time.monotonic()
    code = subprocess.call(cmd)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(f"{now:%Y-%m-%dT%H:%MZ} learn={'yes' if learn else 'no'} "
                 f"seconds={round(time.monotonic() - t0)} exit={code}\n")
    status = {0: "published", 3: "HELD (a check failed; atlas unchanged)", 2: "missing keys"}.get(code, "error")
    print(f"[scheduler] finished: {status} (exit {code})", flush=True)
    return code


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="peptide-scheduler", description=__doc__.split("\n")[0])
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--next", action="store_true")
    a = ap.parse_args(argv)
    day, hour = os.environ.get("WATCH_DAY", "mon"), int(os.environ.get("WATCH_HOUR", "7"))
    if day.lower()[:3] not in DAYS or not 0 <= hour <= 23:
        print(f"bad schedule: WATCH_DAY={day} WATCH_HOUR={hour}", file=sys.stderr)
        return 2
    if a.next:
        print(next_run(datetime.now(timezone.utc), day, hour).isoformat())
        return 0
    if a.once:
        return run_once()
    print(f"[scheduler] weekly on {day} at {hour:02d}:00 UTC; learning {os.environ.get('WATCH_LEARN', 'monthly')}",
          flush=True)
    while True:
        when = next_run(datetime.now(timezone.utc), day, hour)
        print(f"[scheduler] next run {when.isoformat()}", flush=True)
        while (wait := (when - datetime.now(timezone.utc)).total_seconds()) > 0:
            time.sleep(min(wait, 3600))  # wake hourly so a changed clock or a long sleep cannot drift far
        run_once()


if __name__ == "__main__":
    raise SystemExit(main())
