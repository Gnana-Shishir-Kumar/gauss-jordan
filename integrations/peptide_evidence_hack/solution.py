#!/usr/bin/env python3
"""Drop-in tracks/2_claim_to_source/solution.py for sergeicu/peptide-evidence-hack, backed by the Gauss agent.

Setup (in the hack repo's environment):
    pip install -e /path/to/gauss          # provides research_agent; needs NEBIUS_API_KEY in the environment
    cp /path/to/gauss/integrations/peptide_evidence_hack/solution.py tracks/2_claim_to_source/solution.py
    python tracks/2_claim_to_source/solution.py --out out/gauss.jsonl
    python -m pephack.scoring.claims --submission out/gauss.jsonl --allow-unconfirmed --resolve
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from pephack.scoring.claims import VERDICTS, load_jsonl

from research_agent.backends.llm import TokenFactoryLLM
from research_agent.backends.structured import OpenFDABackend, PubMedBackend
from research_agent.config import get_settings
from research_agent.peptide.extract import Cache
from research_agent.peptide.track2 import resolve_claim as _resolve

_S = get_settings()
_CTX = dict(llm=TokenFactoryLLM.from_settings(_S), settings=_S, cache=Cache(Path("cache/gauss")),
            pubmed=PubMedBackend.from_settings(_S), fda=OpenFDABackend.from_settings(_S))


def resolve_claim(claim: dict[str, Any]) -> dict[str, Any]:
    r = asyncio.run(_resolve(claim, log=lambda *_: None, **_CTX))
    return {"verdict": r["verdict"], "cited_ids": r["cited_ids"], "note": r["note"]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", default="data/gold/claims.jsonl")
    ap.add_argument("--out", default="out/gauss.jsonl")
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as fh:
        for item in load_jsonl(args.gold):
            try:
                answer = resolve_claim(item)
            except Exception as exc:  # noqa: BLE001
                answer = {"verdict": "no_evidence_found", "cited_ids": [],
                          "note": f"agent error: {type(exc).__name__}: {exc}"}
            assert answer["verdict"] in VERDICTS, answer["verdict"]
            fh.write(json.dumps({"id": item["id"], **answer}) + "\n")
            print(f"{item['id']:>5}  {item['compound']:<16} -> {answer['verdict']}")
    print(f"\nwrote {out}\nnow: python -m pephack.scoring.claims --submission {out} --resolve --allow-unconfirmed")


if __name__ == "__main__":
    main()
