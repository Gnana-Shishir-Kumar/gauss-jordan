"""peptide-audit: audit peptide claims against PubMed, FAERS and Drugs@FDA; write CSVs and atlas.html.

  uv run peptide-audit                                  # built-in catalog (incl. positive and negative controls)
  uv run peptide-audit --peptides bpc-157,semaglutide   # a subset
  uv run peptide-audit --peptides bpc-157 --claims-url https://vendor.example/bpc-157   # claims from a vendor page
  uv run peptide-audit --peptides bpc-157 --claims-file forum_post.txt                  # claims from pasted text
  uv run peptide-audit --atlas-only                     # rebuild atlas.html from existing CSVs (no API calls)

Exit codes: 0 done · 1 failed · 2 missing keys · 7 no peptides selected.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from ..config import get_settings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="peptide-audit", description=__doc__.split("\n")[0])
    ap.add_argument("--peptides", help="comma-separated ids or names from the catalog (default: all)")
    ap.add_argument("--catalog", help="JSON catalog file (default: built-in)")
    ap.add_argument("--out", default="results/peptide")
    ap.add_argument("--per-claim", type=int, default=8, help="PubMed papers per claim (default 8)")
    ap.add_argument("--max-papers", type=int, default=30, help="cap on papers audited per peptide (default 30)")
    ap.add_argument("--claims-file", help="vendor/forum text to take claims from (needs exactly one --peptides)")
    ap.add_argument("--claims-url", help="vendor/forum URL to take claims from, via Tavily Extract")
    ap.add_argument("--atlas-only", action="store_true")
    ap.add_argument("--no-repair", action="store_true", help="turn off the in-run repair loop (on by default)")
    ap.add_argument("--refresh-search", action="store_true",
                    help="ask PubMed again instead of reusing the stored search snapshot (results may change)")
    a = ap.parse_args(argv)

    from . import atlas
    out = Path(a.out)
    if a.atlas_only:
        print(atlas.build(out))
        return 0

    from ..backends.llm import TokenFactoryLLM
    from .audit import run_audit
    from .catalog import load_catalog, with_claims
    from .intake import claims_from_text, fetch_page

    settings = get_settings()
    if not settings.nebius_api_key:
        print("NEBIUS_API_KEY is not set (see .env.example).", file=sys.stderr)
        return 2
    peptides = load_catalog(a.catalog, a.peptides.split(",") if a.peptides else None)
    if not peptides:
        print("No peptides matched --peptides.", file=sys.stderr)
        return 7
    llm = TokenFactoryLLM.from_settings(settings)

    async def go():
        nonlocal peptides
        if a.claims_file or a.claims_url:
            if len(peptides) != 1:
                raise SystemExit("--claims-file/--claims-url need exactly one --peptides")
            if a.claims_url and not settings.tavily_api_key:
                raise SystemExit("TAVILY_API_KEY is needed for --claims-url")
            text = Path(a.claims_file).read_text(encoding="utf-8") if a.claims_file else await fetch_page(
                settings, a.claims_url)
            claims = await claims_from_text(llm, settings, peptides[0], text, a.claims_url or a.claims_file)
            print(f"Claims taken from {a.claims_url or a.claims_file}:")
            for c in claims:
                print(f"  [{c.id}] {c.text}")
            peptides = [with_claims(peptides[0], claims)]
        print(f"Auditing {len(peptides)} peptide(s) -> {out}")
        return await run_audit(peptides, llm=llm, settings=settings, out_dir=out, per_claim=a.per_claim,
                               max_papers=a.max_papers, refresh_search=a.refresh_search,
                               repair=not a.no_repair)

    try:
        run = asyncio.run(go())
    except SystemExit as e:
        print(e, file=sys.stderr)
        return 1
    path = atlas.build(out)
    print(f"{run['llm_calls']} model calls, {run['pubmed_calls']} PubMed calls, {run['seconds']}s; "
          f"{len(run['errors'])} errors")
    if run["searches_cached"]:
        print(f"PubMed searches: {run['searches_cached']} reused from the snapshot of {run['search_snapshot']}, "
              f"{run['searches_fresh']} new (--refresh-search to re-query)")
    for e in run["errors"][:10]:
        print("  !", e)
    print(f"Atlas: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
