"""Eval gate and learning loop for the peptide audit.

  score      the extraction + gates against evals/peptide/gold.jsonl (labelled paper x claim items). Per item: whether
             it should count as evidence (2 points), and when it should, stance and evidence level (1 point each).
             Items are split train/test by PMID, so lessons proposed from train failures are judged on unseen papers.
  invariants checks that must hold for any audit output: controls behave, nothing excluded is counted, every counted
             finding quotes valid sentences.
  learn      one round: score -> propose lessons from train failures (STRONG model) -> re-score with each candidate ->
             accept only if the total improves and the held-out half does not drop -> write the ledger.

This is the "system that prompts itself": the prompt changes only through measured improvements, every candidate and
its scores are logged, and a regression gate (`--gate`) stops a change that makes the audit worse.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from ..backends.llm import LLMClient
from ..backends.structured import PubMedBackend
from ..config import Settings
from . import lessons as ledger
from .catalog import load_catalog
from .extract import Cache, findings_for

GOLD = Path("evals/peptide/gold.jsonl")
# Verdicts certain enough to be invariants (several large independent RCTs). Other control claims are judged by the
# gold set instead: e.g. semaglutide's cardiovascular claim can honestly come out "limited human".
POSITIVE_EXPECT = {("semaglutide", "weight"): ("supported_human",)}


def load_gold(path: Path = GOLD) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def split_of(pmid: str) -> str:
    return "test" if int(hashlib.sha1(pmid.encode()).hexdigest(), 16) % 2 else "train"


def _score_item(g: dict, row: dict | None) -> dict:
    got_ev = bool(row and row["counts"] and row["level"] != "review")
    got_stance = row["stance"] if row else "not_addressed"
    got_level = row["level"] if row else ""
    ok_ev = got_ev == g["evidence"]
    pts, possible = (2 if ok_ev else 0), 2
    ok_stance = ok_level = None
    if g["evidence"]:
        possible += 2
        ok_stance = got_stance in g["stance_in"]
        ok_level = got_level in g["level_in"]
        pts += int(ok_stance) + int(ok_level)
    return {**g, "split": split_of(g["pmid"]), "got_evidence": got_ev, "got_stance": got_stance,
            "got_level": got_level, "got_basis": row.get("basis") if row else None,
            "got_alone": row.get("peptide_alone") if row else None,
            "got_entailment": row.get("gate_entailment") if row else None,
            "ok_evidence": ok_ev, "ok_stance": ok_stance, "ok_level": ok_level, "points": pts, "possible": possible,
            "correct": pts == possible}


def summarize(items: list[dict]) -> dict:
    def frac(xs):
        p = sum(i["possible"] for i in xs)
        return round(sum(i["points"] for i in xs) / p, 4) if p else None

    pos = [i for i in items if i["evidence"]]
    got = [i for i in items if i["got_evidence"]]
    tp = sum(1 for i in items if i["evidence"] and i["got_evidence"])
    return {"score": frac(items), "train": frac([i for i in items if i["split"] == "train"]),
            "test": frac([i for i in items if i["split"] == "test"]),
            "evidence_precision": round(tp / len(got), 3) if got else None,
            "evidence_recall": round(tp / len(pos), 3) if pos else None,
            "items_correct": sum(i["correct"] for i in items), "items": len(items)}


async def score(lessons: tuple[str, ...], *, llm: LLMClient, settings: Settings, cache: Cache,
                pubmed: PubMedBackend | None = None, gold: list[dict] | None = None, repair: bool = True) -> dict:
    from .audit import _records

    gold = gold if gold is not None else load_gold()
    pubmed = pubmed or PubMedBackend.from_settings(settings)
    catalog = {p.id: p for p in load_catalog()}
    usage = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "errors": []}
    pairs = sorted({(g["peptide"], g["pmid"]) for g in gold})
    recs = {r.pmid: r for r in await _records(pubmed, cache, sorted({p for _, p in pairs}))}
    sem = asyncio.Semaphore(settings.limits.max_concurrency)

    async def one(pep: str, pmid: str):
        if pmid not in recs:
            usage["errors"].append(f"record {pmid} not found")
            return (pep, pmid), []
        return (pep, pmid), await findings_for(llm, settings, cache, catalog[pep], recs[pmid], sem, usage, lessons,
                                                    repair)

    rows = dict(await asyncio.gather(*(one(p, m) for p, m in pairs)))
    items = []
    for g in gold:
        row = next((r for r in rows.get((g["peptide"], g["pmid"]), []) if r["claim_id"] == g["claim_id"]), None)
        item = _score_item(g, row)
        if not item["correct"] and g["pmid"] in recs:
            item["sentences"] = " ".join(f"S{i}: {s}" for i, s in enumerate(recs[g["pmid"]].sentences))
        items.append(item)
    return {"lessons": list(lessons), "repair": repair, "summary": summarize(items), "items": items, "usage": usage}


def invariants(out_dir: Path) -> list[dict]:
    import csv

    def rows(name):
        p = out_dir / name
        return list(csv.DictReader(p.open(encoding="utf-8"))) if p.is_file() else []

    cells, finds = rows("cells.csv"), rows("findings.csv")
    checks = []

    def check(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    neg = [c for c in cells if c.get("control") == "negative"]
    if neg:
        bad = [c["claim_id"] for c in neg if c["verdict"] != "no_primary_source"]
        check("negative control has no primary source for every claim", not bad, ", ".join(bad))
    for (pep, claim), want in POSITIVE_EXPECT.items():
        c = next((c for c in cells if c["peptide"] == pep and c["claim_id"] == claim), None)
        if c:
            check(f"positive control {pep}/{claim} is {' or '.join(want)}", c["verdict"] in want, c["verdict"])
    bad = [f"{f['pmid']}/{f['claim_id']}" for f in finds if f.get("counts") == "True" and f.get("excluded")]
    check("no excluded finding (background, combination) is counted", not bad, ", ".join(bad[:5]))
    bad = [f"{f['pmid']}/{f['claim_id']}" for f in finds if f.get("counts") == "True"
           and (f.get("gate_ids") != "pass" or not f.get("quote"))]
    check("every counted finding quotes valid sentences", not bad, ", ".join(bad[:5]))
    bad = [f"{f['pmid']}/{f['claim_id']}" for f in finds if f.get("level", "").startswith("human")
           and f.get("species") not in ("human", "unknown")]
    check("no human evidence level on a non-human finding", not bad, ", ".join(bad[:5]))
    return checks


def accept(before: dict, after: dict) -> bool:
    """Keep a lesson only if the total score rises, the held-out half does not drop, and evidence precision does not
    drop. Precision is separate because the score can rise by finding more evidence while also counting something
    that is not evidence; for an audit, a false "supported" is worse than a missed one. (The first live lesson raised
    the score 0.914 -> 0.933 but dropped precision 1.0 -> 0.944 by counting endogenous thymosin beta-4 as TB-500.)"""
    return ((after["score"] or 0) > (before["score"] or 0) and (after["test"] or 0) >= (before["test"] or 0)
            and (after["evidence_precision"] or 0) >= (before["evidence_precision"] or 0))


async def learn(*, llm: LLMClient, settings: Settings, cache: Cache, pubmed: PubMedBackend | None = None,
                gold: list[dict] | None = None, root: Path | None = None, log=print) -> dict:
    current = list(ledger.load(root))
    texts = tuple(x["text"] for x in current)
    base = await score(texts, llm=llm, settings=settings, cache=cache, pubmed=pubmed, gold=gold)
    b = base["summary"]
    log(f"baseline: score {b['score']} (train {b['train']}, test {b['test']}), {b['items_correct']}/{b['items']} items")
    cases = [i for i in base["items"] if i["split"] == "train" and not i["correct"]]
    if len(current) >= ledger.MAX_LESSONS:
        log(f"ledger full ({ledger.MAX_LESSONS} lessons); not proposing")
        return {"baseline": b, "accepted": [], "rejected": []}
    candidates = await ledger.propose(llm, settings, cases, texts)
    log(f"{len(cases)} train failures -> {len(candidates)} candidate lessons")
    accepted, rejected = [], []
    for cand in candidates:
        trial = await score(texts + (cand,), llm=llm, settings=settings, cache=cache, pubmed=pubmed, gold=gold)
        t = trial["summary"]
        ok = accept(b, t)
        entry = {"lesson": cand, "decision": "accepted" if ok else "rejected", "before": b, "after": t,
                 "train_failures_seen": len(cases), "model": settings.models.strong}
        ledger.log_candidate(entry, root)
        log(f"  {'ACCEPT' if ok else 'reject'} {t['score']} (test {t['test']}) vs {b['score']} (test {b['test']}): "
            f"{cand}")
        if ok:
            current.append({"text": cand, "added": entry_time(), "score_before": b["score"],
                            "score_after": t["score"], "test_before": b["test"], "test_after": t["test"]})
            ledger.save(current, root)
            texts, b = texts + (cand,), t
            accepted.append(cand)
        else:
            rejected.append(cand)
    return {"baseline": base["summary"], "final": b, "accepted": accepted, "rejected": rejected}


def entry_time() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
