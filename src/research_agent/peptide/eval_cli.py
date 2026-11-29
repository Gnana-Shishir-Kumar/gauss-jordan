"""peptide-eval: score the extraction against the labelled set, check invariants, and learn lessons.

  uv run peptide-eval score                    # with the accepted lessons; writes evals/peptide/results/score-*.json
  uv run peptide-eval score --no-lessons       # the bare prompt, for comparison
  uv run peptide-eval score --gate             # exit 1 if the score drops below evals/peptide/baseline.json
  uv run peptide-eval score --save-baseline    # make this score the new baseline
  uv run peptide-eval invariants results/peptide
  uv run peptide-eval learn                    # one learning round; updates lessons.json and ledger.jsonl

Model outputs are cached in results/peptide/cache (shared with peptide-audit), so re-scoring an unchanged prompt is free.
Exit codes: 0 ok · 1 gate or invariant failed · 2 missing keys.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from ..config import get_settings
from . import evaluate, lessons as ledger
from .extract import Cache

ROOT = Path("evals/peptide")
TOLERANCE = 0.02  # model calls are not fully deterministic; a drop smaller than this is noise, not a regression


def _print_summary(s: dict) -> None:
    print(f"score {s['score']}  (train {s['train']}, test {s['test']})  items {s['items_correct']}/{s['items']}  "
          f"evidence precision {s['evidence_precision']}  recall {s['evidence_recall']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="peptide-eval", description=__doc__.split("\n")[0])
    ap.add_argument("--cache", default="results/peptide/cache", help="model/record cache shared with peptide-audit")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score")
    s.add_argument("--no-lessons", action="store_true")
    s.add_argument("--no-repair", action="store_true", help="score with the in-run repair loop off")
    s.add_argument("--gate", action="store_true")
    s.add_argument("--save-baseline", action="store_true")
    i = sub.add_parser("invariants")
    i.add_argument("out_dir", nargs="?", default="results/peptide")
    sub.add_parser("learn")
    a = ap.parse_args(argv)

    if a.cmd == "invariants":
        checks = evaluate.invariants(Path(a.out_dir))
        for c in checks:
            print(f"{'ok  ' if c['ok'] else 'FAIL'} {c['check']}{(': ' + c['detail']) if c['detail'] else ''}")
        return 0 if all(c["ok"] for c in checks) else 1

    settings = get_settings()
    if not settings.nebius_api_key:
        print("NEBIUS_API_KEY is not set (see .env.example).", file=sys.stderr)
        return 2
    from ..backends.llm import TokenFactoryLLM

    llm = TokenFactoryLLM.from_settings(settings)
    cache = Cache(Path(a.cache))

    if a.cmd == "learn":
        res = asyncio.run(evaluate.learn(llm=llm, settings=settings, cache=cache))
        print(f"accepted {len(res['accepted'])}, rejected {len(res['rejected'])}; "
              f"score {res['baseline']['score']} -> {res.get('final', res['baseline'])['score']}")
        return 0

    lessons = () if a.no_lessons else ledger.accepted_lessons()
    res = asyncio.run(evaluate.score(lessons, llm=llm, settings=settings, cache=cache, repair=not a.no_repair))
    summ = res["summary"]
    print(f"{len(lessons)} lesson(s) in the prompt; repair {'off' if a.no_repair else 'on'}")
    _print_summary(summ)
    for it in res["items"]:
        if not it["correct"]:
            print(f"  x [{it['split']}] {it['peptide']} {it['claim_id']} PMID {it['pmid']}: got evidence="
                  f"{it['got_evidence']} stance={it['got_stance']} level={it['got_level']} "
                  f"(entailment {it['got_entailment']}, basis {it['got_basis']}); expected evidence={it['evidence']}"
                  + (f" stance {it['stance_in']} level {it['level_in']}" if it["evidence"] else ""))
    for e in res["usage"]["errors"]:
        print("  !", e)
    out = ROOT / "results"
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (out / f"score-{stamp}.json").write_text(json.dumps({k: v for k, v in res.items()}, indent=2, ensure_ascii=False),
                                             encoding="utf-8")
    base_p = ROOT / "baseline.json"
    if a.save_baseline:
        base_p.write_text(json.dumps({"summary": summ, "lessons": list(lessons), "saved": stamp}, indent=2) + "\n",
                          encoding="utf-8")
        print(f"baseline saved: {summ['score']}")
    if a.gate:
        if not base_p.is_file():
            print("no baseline.json yet (run with --save-baseline)", file=sys.stderr)
            return 1
        base = json.loads(base_p.read_text(encoding="utf-8"))["summary"]
        if (summ["score"] or 0) < (base["score"] or 0) - TOLERANCE:
            print(f"GATE FAILED: score {summ['score']} < baseline {base['score']} - {TOLERANCE}")
            return 1
        print(f"gate passed: {summ['score']} vs baseline {base['score']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
