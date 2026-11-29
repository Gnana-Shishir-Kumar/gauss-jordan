"""peptide-watch: scheduled re-audit that publishes only what passes the checks and reports what changed.

  uv run peptide-watch                      # new papers since the last watch, FAERS/FDA refresh, checks, diff
  uv run peptide-watch --learn              # also one learning round first (about 12 min, ~200 model calls)
  uv run peptide-watch --discover           # also look for new vendor claims with Tavily (needs TAVILY_API_KEY)
  uv run peptide-watch --since 2026/11/01   # override the "added since" date

Report: <out>/watch/latest.md. Exit codes: 0 published · 2 missing keys · 3 held (a check failed; atlas unchanged).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from ..config import get_settings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="peptide-watch", description=__doc__.split("\n")[0])
    ap.add_argument("--peptides", help="comma-separated ids (default: the whole catalog)")
    ap.add_argument("--out", default="results/peptide")
    ap.add_argument("--since", help="YYYY/MM/DD; default: the published run's watch or snapshot date")
    ap.add_argument("--learn", action="store_true")
    ap.add_argument("--discover", action="store_true")
    ap.add_argument("--no-gate", action="store_true", help="skip the eval gate (invariants still run)")
    a = ap.parse_args(argv)

    settings = get_settings()
    if not settings.nebius_api_key:
        print("NEBIUS_API_KEY is not set (see .env.example).", file=sys.stderr)
        return 2
    from ..backends.llm import TokenFactoryLLM
    from .catalog import load_catalog
    from .watch import watch

    rep = asyncio.run(watch(load_catalog(only=a.peptides.split(",") if a.peptides else None),
                            llm=TokenFactoryLLM.from_settings(settings), settings=settings, out_dir=Path(a.out),
                            since=a.since, learn=a.learn, discover=a.discover, gate=not a.no_gate))
    print(Path(rep["report"]).read_text(encoding="utf-8"))
    return 0 if rep["status"] == "published" else 3


if __name__ == "__main__":
    raise SystemExit(main())
