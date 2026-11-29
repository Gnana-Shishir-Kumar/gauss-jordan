"""The watcher: re-audit on a schedule, publish only what passes the checks, and report what changed.

One run:
  1. (optional) one learning round (evaluate.learn): a lesson is kept only if it improves the held-out eval;
  2. audit into a staging folder: the pinned papers (cached findings) plus papers ADDED to PubMed since the last watch;
     FDA approval, FAERS and PubMed totals are re-asked every run;
  3. checks on the staged output: invariants (controls, nothing excluded counted, quotes valid) and the eval gate;
  4. diff against the published run: verdict changes, new counted evidence, safety changes, new papers;
  5. publish (archive the old run under history/, move staging in, rebuild atlas.html) only if every check passed;
     otherwise hold: the published atlas stays as it was and the report says why;
  6. (optional) look for new vendor claims with Tavily; they are listed for approval, never audited automatically;
  7. write watch/<stamp>.md and .json (and watch/latest.md).

Nothing is sent anywhere: the report is a file. Publishing the atlas beyond this folder stays a human decision.
"""

from __future__ import annotations

import csv
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from ..backends.llm import LLMClient
from ..config import Settings
from . import atlas, evaluate
from .aggregate import STRENGTH, VERDICT_LABELS
from .audit import run_audit
from .catalog import Peptide
from .extract import Cache
from .lessons import accepted_lessons

FILES = ("cells.csv", "findings.csv", "groups.csv", "safety.csv", "run.json", "atlas.html")
FAERS_JUMP = 0.10  # report a FAERS increase of 10% or more (and at least 5 reports) as a signal


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _rows(d: Path, name: str) -> list[dict]:
    p = d / name
    return list(csv.DictReader(p.open(encoding="utf-8"))) if p.is_file() else []


def _int(v) -> int:
    try:
        return int(float(v or 0))
    except (TypeError, ValueError):
        return 0


def last_watch_date(out_dir: Path) -> str | None:
    """YYYY/MM/DD of the published run's watch date, or its search snapshot, for the 'added since' query."""
    p = out_dir / "run.json"
    if not p.is_file():
        return None
    run = json.loads(p.read_text(encoding="utf-8"))
    stamp = run.get("watched_at") or run.get("search_snapshot") or run.get("generated")
    return stamp[:10].replace("-", "/") if stamp else None


def diff(old: Path, new: Path) -> dict:
    oc = {(r["peptide"], r["claim_id"]): r for r in _rows(old, "cells.csv")}
    nc = {(r["peptide"], r["claim_id"]): r for r in _rows(new, "cells.csv")}
    of = {(r["pmid"], r["peptide"], r["claim_id"]) for r in _rows(old, "findings.csv") if r.get("counts") == "True"}
    nf = _rows(new, "findings.csv")
    verdicts, evidence, lolo = [], [], []
    for k, c in nc.items():
        o = oc.get(k)
        if o is None:
            verdicts.append({"peptide": k[0], "claim_id": k[1], "from": None, "to": c["verdict"], "claim": c["claim"]})
            continue
        if o["verdict"] != c["verdict"]:
            direction = ("stronger" if STRENGTH[c["verdict"]] > STRENGTH[o["verdict"]] else
                         "weaker" if STRENGTH[c["verdict"]] < STRENGTH[o["verdict"]] else "changed")
            verdicts.append({"peptide": k[0], "claim_id": k[1], "from": o["verdict"], "to": c["verdict"],
                             "direction": direction, "claim": c["claim"]})
        if o.get("survives_leave_one_lab_out") != c.get("survives_leave_one_lab_out"):
            lolo.append({"peptide": k[0], "claim_id": k[1], "from": o.get("survives_leave_one_lab_out"),
                         "to": c.get("survives_leave_one_lab_out")})
    for r in nf:
        if r.get("counts") == "True" and r.get("level") != "review" and                 (r["pmid"], r["peptide"], r["claim_id"]) not in of:
            evidence.append({k: r.get(k) for k in ("peptide", "claim_id", "pmid", "title", "year", "stance", "level",
                                                   "species", "subjects_n", "quote", "url", "new_since_last")})
    new_papers = sorted({(r["peptide"], r["pmid"], r["title"]) for r in nf if r.get("new_since_last") == "True"})
    os_ = {r["peptide"]: r for r in _rows(old, "safety.csv")}
    safety = []
    for r in _rows(new, "safety.csv"):
        o = os_.get(r["peptide"])
        if not o:
            continue
        a, b = _int(o.get("faers_reports")), _int(r.get("faers_reports"))
        if b != a:
            signal = b - a >= 5 and (a == 0 or (b - a) / a >= FAERS_JUMP)
            safety.append({"peptide": r["peptide"], "what": "FAERS reports", "from": a, "to": b, "signal": signal,
                           "top": r.get("faers_top_reactions", "")})
        for key, label in (("fda_approved", "FDA approval"), ("first_approval", "first approval date")):
            if (o.get(key) or "") != (r.get(key) or ""):
                safety.append({"peptide": r["peptide"], "what": label, "from": o.get(key), "to": r.get(key),
                               "signal": True})
        a, b = _int(o.get("pubmed_case_reports")), _int(r.get("pubmed_case_reports"))
        if b > a:  # a signal only for unapproved peptides: approved drugs accrue case reports routinely
            safety.append({"peptide": r["peptide"], "what": "PubMed case reports", "from": a, "to": b,
                           "signal": r.get("fda_approved") != "True"})
    return {"verdicts": verdicts, "new_evidence": evidence, "leave_one_lab_out": lolo, "safety": safety,
            "new_papers": [{"peptide": p, "pmid": m, "title": t} for p, m, t in new_papers],
            "papers_added": sum(_int(r.get("new_papers")) for r in _rows(new, "safety.csv")),
            "changed": bool(verdicts or evidence or lolo or [s for s in safety if s["signal"]])}


def _publish(out_dir: Path, staging: Path) -> Path | None:
    archived = None
    if (out_dir / "run.json").is_file():
        prev = json.loads((out_dir / "run.json").read_text(encoding="utf-8"))
        stamp = (prev.get("watched_at") or prev.get("generated") or "unknown").replace(":", "").replace("-", "")
        archived = out_dir / "history" / stamp
        archived.mkdir(parents=True, exist_ok=True)
        for f in FILES:
            if (out_dir / f).is_file():
                shutil.copy2(out_dir / f, archived / f)
    for f in FILES:
        if (staging / f).is_file():
            shutil.copy2(staging / f, out_dir / f)
    atlas.build(out_dir)
    return archived


async def discover_claims(peptides: list[Peptide], settings: Settings, llm: LLMClient, log=print) -> list[dict]:
    """Vendor pages for each peptide (Tavily, basic depth) -> claims not already in the catalog. Listed for approval;
    never audited automatically, because a new claim needs a human to decide it is worth testing."""
    from ..backends.tavily import TavilyBackend
    from .intake import claims_from_text

    tav = TavilyBackend.from_settings(settings)
    out = []
    for p in peptides:
        if p.control:
            continue
        res = await tav.search(f"{p.name} peptide benefits dosage buy", depth="basic", max_results=3,
                               include_domains=[], start_date=None)
        urls = [h.url for h in res.hits[:2]]
        if not urls:
            continue
        pages = await tav.extract(urls)
        known = {c.id for c in p.claims} | {c.text.lower() for c in p.claims}
        for url, text in pages.pages.items():
            try:
                found = await claims_from_text(llm, settings, p, text, url)
            except Exception as exc:  # noqa: BLE001
                log(f"  discovery {url}: {type(exc).__name__}")
                continue
            for c in found:
                if c.id not in known and c.text.lower() not in known:
                    out.append({"peptide": p.id, "claim_id": c.id, "claim": c.text, "kind": c.kind,
                                "claimed_dose": c.claimed_dose, "source": url})
                    known.add(c.id)
    return out


def report_md(rep: dict) -> str:
    d = rep["diff"]
    lines = [f"# Peptide watch · {rep['watched_at']}", "",
             f"**Status: {rep['status']}**: {rep['status_reason']}", "",
             f"Papers added to PubMed since {rep['since'] or 'the start'}: {d['papers_added']} "
             f"({len(d['new_papers'])} with findings) · "
             f"model calls {rep['usage'].get('llm_calls') or 0} (repairs {rep['usage'].get('repair_calls') or 0}) · "
             f"tokens {rep['usage'].get('input_tokens', 0)} in / {rep['usage'].get('output_tokens', 0)} out · "
             f"{rep['seconds']}s", ""]
    if not d["changed"]:
        lines += ["No verdict, evidence or safety change.", ""]
    if d["verdicts"]:
        lines.append("## Verdict changes")
        for v in d["verdicts"]:
            frm = VERDICT_LABELS.get(v["from"], "new claim") if v["from"] else "new claim"
            lines.append(f"- **{v['peptide']} · {v['claim_id']}**: {frm} → **{VERDICT_LABELS[v['to']]}**"
                         f"{(' (' + v['direction'] + ')') if v.get('direction') else ''}. \"{v['claim']}\"")
        lines.append("")
    if d["new_evidence"]:
        lines.append("## New counted evidence")
        for e in d["new_evidence"]:
            lines.append(f"- {e['peptide']} · {e['claim_id']}: {e['stance']} ({e['level']}, {e['species']}"
                         f"{', n=' + str(e['subjects_n']) if e.get('subjects_n') else ''}), "
                         f"[PMID {e['pmid']}]({e['url']}) {e['year'] or ''}: {e['title']}")
        lines.append("")
    if d["leave_one_lab_out"]:
        lines.append("## Leave-one-lab-out changes")
        lines += [f"- {x['peptide']} · {x['claim_id']}: survives {x['from']} → {x['to']}" for x in
                  d["leave_one_lab_out"]]
        lines.append("")
    if d["safety"]:
        lines.append("## Safety record")
        for s in d["safety"]:
            lines.append(f"- {'⚠ ' if s['signal'] else ''}{s['peptide']}: {s['what']} {s['from']} → {s['to']}"
                         + (f" (top: {s['top'][:160]})" if s.get("top") and s["what"] == "FAERS reports" else ""))
        lines.append("")
    if d["new_papers"]:
        lines.append("## New papers with findings")
        lines += [f"- {p['peptide']}: PMID {p['pmid']}: {p['title']}" for p in d["new_papers"]]
        lines.append("")
    if rep.get("new_claims"):
        lines.append("## New vendor claims seen (not audited; add to the catalog to test them)")
        lines += [f"- {c['peptide']}: \"{c['claim']}\" ({c['source']})" for c in rep["new_claims"]]
        lines.append("")
    if rep.get("learn"):
        lr = rep["learn"]
        lines.append("## Learning round")
        lines.append(f"- accepted {len(lr.get('accepted', []))}, rejected {len(lr.get('rejected', []))}; "
                     f"eval {lr['baseline']['score']} → {lr.get('final', lr['baseline'])['score']}")
        lines += [f"  - kept: {t}" for t in lr.get("accepted", [])]
        lines.append("")
    lines.append("## Checks")
    lines += [f"- {'ok' if c['ok'] else 'FAILED'}: {c['check']}{(' (' + str(c['detail']) + ')') if c.get('detail') else ''}"
              for c in rep["checks"]]
    lines += ["", "_Research audit, not medical or dosing advice. Report written by the peptide watcher._", ""]
    return "\n".join(lines)


async def watch(peptides: list[Peptide], *, llm: LLMClient, settings: Settings, out_dir: Path,
                since: str | None = None, learn: bool = False, discover: bool = False, gate: bool = True,
                per_claim: int = 8, max_papers: int = 30, pubmed=None, fda=None, log=print) -> dict:
    t0 = _now()
    stamp = t0.strftime("%Y%m%dT%H%M%SZ")
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = out_dir / "cache"
    cache = Cache(cache_dir)
    since = since or last_watch_date(out_dir)
    rep: dict = {"watched_at": t0.strftime("%Y-%m-%dT%H:%M:%SZ"), "since": since, "checks": []}

    if learn and evaluate.GOLD.is_file():
        log("learning round ...")
        rep["learn"] = await evaluate.learn(llm=llm, settings=settings, cache=cache, pubmed=pubmed, log=log)

    staging = out_dir / ".staging"
    if staging.exists():
        shutil.rmtree(staging)
    log(f"auditing (new papers since {since or 'the start'}) ...")
    run = await run_audit(peptides, llm=llm, settings=settings, out_dir=staging, cache_dir=cache_dir,
                          per_claim=per_claim, max_papers=max_papers, pubmed=pubmed, fda=fda, log=log,
                          new_since=since, lessons=accepted_lessons())
    run["watched_at"] = rep["watched_at"]
    (staging / "run.json").write_text(json.dumps(run, indent=2), encoding="utf-8")
    atlas.build(staging)
    rep["usage"] = {k: run.get(k) for k in ("llm_calls", "repair_calls", "input_tokens", "output_tokens",
                                             "pubmed_calls", "openfda_calls")}

    rep["checks"] = evaluate.invariants(staging)
    if run.get("errors"):
        rep["checks"].append({"check": "audit ran without errors", "ok": False,
                              "detail": "; ".join(run["errors"][:3])})
    if gate and evaluate.GOLD.is_file() and Path("evals/peptide/baseline.json").is_file():
        res = await evaluate.score(accepted_lessons(), llm=llm, settings=settings, cache=cache, pubmed=pubmed)
        base = json.loads(Path("evals/peptide/baseline.json").read_text(encoding="utf-8"))["summary"]
        from .eval_cli import TOLERANCE
        s = res["summary"]
        rep["checks"].append({"check": f"eval gate (score >= baseline {base['score']} - {TOLERANCE})",
                              "ok": (s["score"] or 0) >= (base["score"] or 0) - TOLERANCE, "detail": s["score"]})

    rep["diff"] = diff(out_dir, staging)
    if discover and settings.tavily_api_key:
        log("looking for new vendor claims ...")
        rep["new_claims"] = await discover_claims(peptides, settings, llm, log)

    ok = all(c["ok"] for c in rep["checks"])
    if ok:
        archived = _publish(out_dir, staging)
        rep["status"] = "published"
        rep["status_reason"] = ("changes published to atlas.html" if rep["diff"]["changed"] else
                                "no changes; atlas refreshed") + (f"; previous run archived in {archived.name}"
                                                                  if archived else "")
    else:
        rep["status"] = "held"
        rep["status_reason"] = ("a check failed, so the published atlas was NOT changed: "
                                + "; ".join(c["check"] for c in rep["checks"] if not c["ok"]))
    rep["seconds"] = round((_now() - t0).total_seconds(), 1)
    wdir = out_dir / "watch"
    wdir.mkdir(exist_ok=True)
    md = report_md(rep)
    (wdir / f"{stamp}.md").write_text(md, encoding="utf-8")
    (wdir / "latest.md").write_text(md, encoding="utf-8")
    (wdir / f"{stamp}.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    rep["report"] = str(wdir / f"{stamp}.md")
    return rep
