"""Peptide claims-vs-evidence audit: PubMed search per claim -> records -> labs -> gated findings -> verdicts,
plus FDA approval, FAERS and case reports. Writes the atlas contract (CSV files) and the HTML atlas.

Contract (out_dir):
  cells.csv     one row per (peptide, claim): verdict, best level, groups, leave-one-lab-out, subjects, dose check
  findings.csv  one row per (paper, claim) finding with species, n, dose, route, quote, sentence ids, gate results
  groups.csv    research groups (author clusters) with label, size, affiliation, PMIDs
  safety.csv    one row per peptide: FDA approval, FAERS report count and top reactions, PubMed case reports
  run.json      settings, prompt version, call counts, tokens, errors
  atlas.html    the artifact (built from the CSVs alone; see atlas.py)
"""

from __future__ import annotations

import asyncio
import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from ..backends.llm import LLMClient
from ..backends.structured import OpenFDABackend, PubMedBackend
from ..config import Settings
from . import aggregate, labs, safety
from .catalog import Peptide
from .extract import PROMPT_VERSION, Cache, findings_for
from .records import Record, claim_query, fetch_records, search_ids, tiab

MAX_DEPTH = 3  # pages of primary results read for a claim that has no counted primary finding yet
HUMAN_WORDS = (" AND (patients[tiab] OR randomized[tiab] OR randomised[tiab] OR \"clinical trial\"[tiab]"
               " OR volunteers[tiab] OR participants[tiab] OR \"case report\"[tiab])")


async def _search(pubmed: PubMedBackend, cache: Cache, query: str, retmax: int, usage: dict,
                  refresh: bool = False) -> tuple[list[str], int]:
    """search_ids with a snapshot in the run cache.

    PubMed's relevance ranking ("Best Match") is not deterministic for large result sets: the same query sent twice
    in a row can return different PMIDs (6 of 8 differed for one semaglutide query). Without a snapshot, the papers
    audited, and so the verdicts, change from run to run. The first run stores each query's PMIDs and total; later
    runs reuse them until `refresh` (CLI --refresh-search) asks PubMed again. run.json records the snapshot date."""
    hit = None if refresh else cache.get("search", query, str(retmax))
    if hit is not None:
        usage["searches_cached"] += 1
        usage["search_snapshot"] = min(filter(None, [usage["search_snapshot"], hit["fetched"]]))
        return hit["ids"], hit["total"]
    ids, total = await search_ids(pubmed, query, retmax)
    usage["pubmed_calls"] += 1
    usage["searches_fresh"] += 1
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cache.put("search", {"ids": ids, "total": total, "fetched": now}, query, str(retmax))
    usage["search_snapshot"] = min(filter(None, [usage["search_snapshot"], now]))
    return ids, total


async def _records(pubmed: PubMedBackend, cache: Cache, pmids: list[str]) -> list[Record]:
    have, need = {}, []
    for p in pmids:
        hit = cache.get("record", p)
        if hit:
            have[p] = Record.from_dict(hit)
        else:
            need.append(p)
    for r in await fetch_records(pubmed, need) if need else []:
        cache.put("record", r.to_dict(), r.pmid)
        have[r.pmid] = r
    return [have[p] for p in pmids if p in have]


async def audit_peptide(peptide: Peptide, *, llm: LLMClient, settings: Settings, pubmed: PubMedBackend,
                        fda: OpenFDABackend, cache: Cache, per_claim: int, max_papers: int, usage: dict,
                        log=print, refresh_search: bool = False, lessons: tuple[str, ...] = (),
                        repair: bool = False, new_since: str | None = None) -> dict:
    """`new_since` (YYYY/MM/DD, the watcher's last date): also ask PubMed for papers ADDED since then (Entrez date)
    and audit them on top of the pinned snapshot, marked new_since_last. Totals (retmax=0 counts) are re-asked too.
    The pinned papers keep their cached findings, so only genuinely new evidence can change a verdict."""
    t0 = time.perf_counter()

    async def search(query: str, retmax: int) -> tuple[list[str], int]:
        return await _search(pubmed, cache, query, retmax, usage, refresh_search or (new_since is not None
                                                                                    and retmax == 0))

    _, name_total = await search(tiab(peptide.terms), 0)
    ordered: list[str] = []
    via: dict[str, str] = {}
    claim_hits: dict[str, int] = {}
    per_claim_ids: list[list[str]] = []
    primary_hits: dict[str, int] = {}
    for c in peptide.claims:
        # Human studies first: PubMed's relevance ranking can bury them under preclinical and formulation papers
        # (GHK-Cu's randomized ulcer trial ranked 27th). Then primary studies, then a couple of any-type hits
        # (reviews, case reports) so the atlas can show them.
        human, _ = await search(claim_query(peptide.terms, c.terms, primary=True) + HUMAN_WORDS,
                                max(3, per_claim // 2))
        prim, primary_hits[c.id] = await search(claim_query(peptide.terms, c.terms, primary=True), per_claim)
        extra, n = await search(claim_query(peptide.terms, c.terms), max(2, per_claim // 4))
        ids = human + [i for i in prim + extra if i not in human]
        ids = list(dict.fromkeys(ids))
        claim_hits[c.id] = n
        for i in ids:
            via.setdefault(i, "name")
        if peptide.proxy_terms:
            pids, pn = await search(claim_query(peptide.proxy_terms, c.terms, primary=True), max(3, per_claim // 2))
            claim_hits[c.id] += pn
            for i in pids:
                via.setdefault(i, "proxy")
            ids = ids + [i for i in pids if i not in ids]
        per_claim_ids.append(ids)
    # interleave claims so every claim gets papers before the cap is reached
    for k in range(max((len(x) for x in per_claim_ids), default=0)):
        for ids in per_claim_ids:
            if k < len(ids) and ids[k] not in ordered:
                ordered.append(ids[k])
    ordered = ordered[:max_papers]
    # Papers earlier watches added stay in the set (pinned in the cache), so they do not vanish once their
    # "added since" window has passed. New ones are pinned below.
    pinned = list(cache.get("pinned", peptide.id) or [])
    ordered += [i for i in pinned if i not in ordered]
    new_pmids: set[str] = set()
    if new_since:
        window = f' AND ("{new_since}"[edat] : "3000"[edat])'
        for c in peptide.claims:
            ids, _ = await search(claim_query(peptide.terms, c.terms) + window, per_claim)
            for i in ids:
                via.setdefault(i, "name")
                if i not in ordered:
                    ordered.append(i)
                    new_pmids.add(i)
        if new_pmids:
            cache.put("pinned", pinned + sorted(new_pmids), peptide.id)
    records = await _records(pubmed, cache, ordered)
    usage["pubmed_calls"] += (len(ordered) + 39) // 40
    for r in records:
        r.matched_via = via.get(r.pmid, "name")
    log(f"  {peptide.name}: {name_total} PubMed records name it; auditing {len(records)} papers"
        + (f" ({len(new_pmids)} added to PubMed since {new_since})" if new_since else ""))

    sem = asyncio.Semaphore(settings.limits.max_concurrency)
    per_paper = await asyncio.gather(*(findings_for(llm, settings, cache, peptide, r, sem, usage, lessons, repair)
                                         for r in records))
    rows = [row for paper in per_paper for row in paper]

    # Read deeper when nothing counts. A claim with no counted primary finding after the first page gets the next
    # page of primary results, up to MAX_DEPTH pages, so "no primary source" means "not in the top N results", not
    # "not in the 8 we happened to read" (GHK-Cu's rat wound study ranked 15th behind formulation papers).
    depth = {c.id: min(per_claim, primary_hits[c.id]) for c in peptide.claims}
    seen = {r.pmid for r in records}
    for page in range(2, MAX_DEPTH + 1):
        weak = [c for c in peptide.claims
                if not any(r["counts"] and r["level"] != "review" for r in rows if r["claim_id"] == c.id)
                and primary_hits[c.id] > per_claim * (page - 1)]
        if not weak:
            break
        more: list[str] = []
        for c in weak:
            ids, _ = await search(claim_query(peptide.terms, c.terms, primary=True), per_claim * page)
            more += [i for i in ids[per_claim * (page - 1):] if i not in seen and i not in more]
            depth[c.id] = min(per_claim * page, primary_hits[c.id])
        if not more:
            continue
        extra_recs = await _records(pubmed, cache, more)
        usage["pubmed_calls"] += (len(more) + 39) // 40
        for r in extra_recs:
            r.matched_via = "name"
        seen |= {r.pmid for r in extra_recs}
        records += extra_recs
        found = await asyncio.gather(*(findings_for(llm, settings, cache, peptide, r, sem, usage, lessons, repair)
                                       for r in extra_recs))
        rows += [row for paper in found for row in paper]
        log(f"    read page {page} for {', '.join(c.id for c in weak)}: {len(extra_recs)} more papers")

    groups = labs.cluster(records)
    group_info = labs.group_labels(records, groups)
    for row in rows:
        row["new_since_last"] = row["pmid"] in new_pmids
        row["group"] = groups.get(row["pmid"], "")
        row["group_label"] = group_info.get(row["group"], {}).get("label", "")

    cells = [aggregate.cell(peptide, c, [r for r in rows if r["claim_id"] == c.id], group_info, claim_hits[c.id])
             for c in peptide.claims]
    for c, cell in zip(peptide.claims, cells):
        cell["primary_hits"], cell["primary_read"] = primary_hits[c.id], depth[c.id]
        if cell["verdict"] == "no_primary_source" and primary_hits[c.id]:
            cell["note"] = (f"No primary study among the top {depth[c.id]} of {primary_hits[c.id]} primary PubMed "
                            f"results. " + cell.get("note", "")).strip()

    appr = await safety.approval(fda, peptide.fda_names or (peptide.name,))
    fa = await safety.faers(fda, peptide.fda_names or (peptide.name,))
    _, case_total = await search(tiab(peptide.terms) + ' AND "case reports"[pt]', 0)
    usage["openfda_calls"] += 2 + max(1, len(peptide.fda_names))
    case_rows = [r for r in records if "Case Reports" in r.pub_types]
    saf = {
        "peptide": peptide.id, "peptide_name": peptide.name, "control": peptide.control, "notes": peptide.notes,
        "pubmed_records_naming": name_total, "papers_audited": len(records),
        "research_groups": len({groups[r.pmid] for r in records}),
        "largest_group_label": group_info.get("G1", {}).get("label", ""),
        "largest_group_share": round(group_info["G1"]["n_papers"] / len(records), 3) if records else None,
        **{k: (", ".join(v) if isinstance(v, list) else v) for k, v in appr.items()},
        **fa,
        "pubmed_case_reports": case_total, "new_papers": len(new_pmids),
        "case_report_pmids": " ".join(r.pmid for r in case_rows),
        "adverse_events_in_findings": "; ".join(sorted({r["adverse_events"] for r in rows
                                                        if r["counts"] and r["adverse_events"]}))[:600],
        "seconds": round(time.perf_counter() - t0, 1),
    }
    if not saf["fda_approved"] and not saf["faers_reports"]:
        saf["faers_note"] = "Unapproved: zero FAERS reports means no surveillance, not no harm."
    else:
        saf["faers_note"] = ""
    for info in group_info.values():
        info["peptide"] = peptide.id
        info["pmids"] = " ".join(info["pmids"])
    return {"cells": cells, "findings": rows, "groups": list(group_info.values()), "safety": saf}


def _write_csv(path: Path, rows: list[dict]) -> None:
    keys: list[str] = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys or ["empty"])
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if v is None else v) for k, v in r.items()})


async def run_audit(peptides: list[Peptide], *, llm: LLMClient, settings: Settings, out_dir: Path,
                    per_claim: int = 8, max_papers: int = 30, pubmed: PubMedBackend | None = None,
                    fda: OpenFDABackend | None = None, log=print, refresh_search: bool = False,
                    usage: dict | None = None, cache_dir: Path | None = None,
                    lessons: tuple[str, ...] | None = None, repair: bool = True,
                    new_since: str | None = None) -> dict:
    """`usage`: pass a dict to watch call counts while the run is going (the web UI does); it is filled in place.
    `cache_dir`: share one model/search cache between output folders (default: out_dir/cache).
    `lessons`: extraction lessons; None loads the accepted ones from the ledger (evals/peptide/lessons.json)."""
    if lessons is None:
        from .lessons import accepted_lessons
        lessons = accepted_lessons()
    out_dir.mkdir(parents=True, exist_ok=True)
    cache = Cache(cache_dir or out_dir / "cache")
    pubmed = pubmed or PubMedBackend.from_settings(settings)
    pubmed_params = pubmed._params

    def _params(**p):  # identify this tool to NCBI by its own name
        d = pubmed_params(**p)
        d["tool"] = "peptide-claims-audit"
        return d

    pubmed._params = _params  # type: ignore[method-assign]
    fda = fda or OpenFDABackend.from_settings(settings)
    fresh = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "pubmed_calls": 0, "openfda_calls": 0,
             "errors": [], "searches_fresh": 0, "searches_cached": 0, "search_snapshot": None}
    if usage is None:
        usage = fresh
    else:
        usage.update(fresh)
    t0 = time.perf_counter()
    all_cells, all_find, all_groups, all_safety = [], [], [], []
    for p in peptides:
        res = await audit_peptide(p, llm=llm, settings=settings, pubmed=pubmed, fda=fda, cache=cache,
                                  per_claim=per_claim, max_papers=max_papers, usage=usage, log=log,
                                  refresh_search=refresh_search, lessons=lessons,
                                  repair=repair, new_since=new_since)
        all_cells += res["cells"]
        all_find += res["findings"]
        all_groups += res["groups"]
        all_safety.append(res["safety"])
    _write_csv(out_dir / "cells.csv", all_cells)
    _write_csv(out_dir / "findings.csv", all_find)
    _write_csv(out_dir / "groups.csv", all_groups)
    _write_csv(out_dir / "safety.csv", all_safety)
    run = {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "prompt_version": PROMPT_VERSION,
           "model_fast": settings.models.fast, "per_claim": per_claim, "max_papers": max_papers,
           "peptides": [p.id for p in peptides], "lessons": list(lessons), "repair": repair, "seconds": round(time.perf_counter() - t0, 1), **usage}
    (out_dir / "run.json").write_text(json.dumps(run, indent=2), encoding="utf-8")
    return run
