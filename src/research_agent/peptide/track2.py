"""Official hack Track 2 (claim to source): resolve each claim to one of the six official verdicts with cited ids.

Interface matches sergeicu/peptide-evidence-hack: resolve_claim(item) takes {id, compound, claim, claim_source,
status_group} and returns {"verdict", "cited_ids", "note"}; a submission is JSONL rows {"id", "verdict", "cited_ids",
"note"} that the official scorer (python -m pephack.scoring.claims) reads unchanged.

Per claim:
  1. factuality (STRONG model): a claim that names no measurable outcome or population is not_a_factual_claim,
     before any search, because no document can settle it;
  2. the same audit as peptide-audit, for that one claim: PubMed search with the claim's own outcome terms, gated
     findings with sentence quotes, repair loop, accepted lessons, evidence levels in code;
  3. the official verdict is mapped IN CODE from the counted findings (reviews never count), and the PMIDs it rests
     on are cited. The note records what was searched, including PubMed's Russian-language record count, since an
     English-only no_evidence_found is "right by luck" (gold c012).
"""

from __future__ import annotations

import asyncio
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..backends.llm import LLMClient
from ..backends.structured import OpenFDABackend, PubMedBackend
from ..config import Settings
from ..prompts import UNTRUSTED_RULE, _clean
from .catalog import Claim, Peptide, load_catalog
from .extract import Cache
from .levels import HUMAN
from .lessons import accepted_lessons
from .records import search_ids, tiab

OFFICIAL = Path("evals/official")
VERDICTS = ["rct_supported", "human_uncontrolled", "animal_only", "contradicted", "no_evidence_found",
            "not_a_factual_claim"]
CONTROL_GROUPS = {"approved", "approved_withdrawn", "approved_elsewhere", "failed", "investigational",
                  "research_only"}
_TRIALS = {"human_trial", "human_rct"}


# --- compounds --------------------------------------------------------------------------------------------------

def _variants(term: str) -> list[str]:
    """Spelling variants PubMed indexes separately: "AOD-9604" also as "AOD9604" and "AOD 9604" (the official query
    lacked "AOD9604" and found 3 records instead of 79)."""
    out = [term]
    if "-" in term and " " not in term:
        out += [term.replace("-", ""), term.replace("-", " ")]
    return out


def _query_terms(q: str) -> tuple[str, ...]:
    terms = [t.strip().strip('"').strip() for t in q.split(" OR ") if t.strip().strip('"').strip()]
    out: list[str] = []
    for t in terms:
        out += [v for v in _variants(t) if v.lower() not in {x.lower() for x in out}]
    return tuple(out)


def official_compounds(path: Path = OFFICIAL / "compounds.csv") -> dict[str, dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return {r["name"].lower(): r for r in csv.DictReader(fh)}


def peptide_for(compound: str, compounds: dict[str, dict] | None = None) -> Peptide:
    """Our curated catalog entry when there is one (it separates TB-500 from thymosin beta-4, which the official
    query merges), else the official compound row: its PubMed query terms and FAERS name."""
    ours = {p.name.lower(): p for p in load_catalog()}
    if compound.lower() in ours:
        return ours[compound.lower()]
    row = (compounds or official_compounds()).get(compound.lower())
    if not row:
        return Peptide(compound.lower(), compound, terms=(compound,), claims=(), fda_names=(compound,))
    return Peptide(row["name"].lower(), row["name"], terms=_query_terms(row["pubmed_query"]) or (row["name"],),
                   claims=(), fda_names=(row["faers_name"] or row["name"],), notes=row.get("notes", ""))


# --- step 1: is it a factual claim, and what to search ------------------------------------------------------------

class ClaimSpec(BaseModel):
    factual: bool
    reason: str = ""
    kind: Literal["efficacy", "safety", "harm", "provenance"] = "efficacy"
    population: str = ""
    terms: list[str] = Field(default_factory=list)


SPEC_SYSTEM = f"""You read one health claim about a peptide, as written online. {UNTRUSTED_RULE}

Decide:
- factual: true if the claim names a measurable outcome or property (e.g. weight loss, HbA1c, tendon healing,
  harm, tolerability, origin) so that a study could confirm or refute it; false if it only uses vague words with no
  outcome, population or comparator ("supports gut health", "overall recovery", "wellness", "optimizes").
- kind: "safety" for claims that it is safe / well tolerated / has no side effects; "harm" for claims that it causes
  or has caused harm; "provenance" for claims about where it comes from or what it is; else "efficacy".
- population: who the claim is about ("humans", "adults with obesity", ...) or "" if not stated.
- terms: 3-8 single words or short phrases for PubMed titles/abstracts that capture the OUTCOME (not the compound
  name). Include the specific tissues or measures a study would name, not only the claim's general words: "soft
  tissue injury" -> ["tendon", "ligament", "muscle", "wound", "healing"]; "fat loss" -> ["weight", "obesity", "fat",
  "body composition"]. For safety/harm claims include words like "adverse", "toxicity",
  "case report", "safety" as fitting.
Reply with only JSON: {{"factual": true, "reason": "...", "kind": "efficacy", "population": "...", "terms": [...]}}"""


async def claim_spec(llm: LLMClient, settings: Settings, item: dict) -> ClaimSpec:
    user = f"Compound: {item['compound']}\nClaim: {_clean(item['claim'])}"
    return (await llm.complete_json(model=settings.models.strong, system=SPEC_SYSTEM, user=user,
                                    schema=ClaimSpec)).data


# --- step 3: map counted findings to the official verdicts --------------------------------------------------------

def map_verdict(findings: list[dict], kind: str) -> tuple[str, list[dict], str]:
    """(official verdict, the findings it rests on, why). Only counted primary findings (not reviews) are used.

    For "safety" claims a supporting finding reports no harm and a contradicting one reports harm; for "harm"
    claims it is the other way round; the extraction prompt states the claim, so stances already follow it."""
    counted = [f for f in findings if f["counts"] and f["level"] != "review"]
    sup = [f for f in counted if f["stance"] == "supports"]
    con = [f for f in counted if f["stance"] in ("contradicts", "no_effect")]
    if not counted:
        return "no_evidence_found", [], "no primary study in the searched set states a finding on this claim"
    rct_sup = [f for f in sup if f["level"] == "human_rct"]
    trial_con = [f for f in con if f["level"] in _TRIALS]
    human_sup = [f for f in sup if f["level"] in HUMAN]
    human_con = [f for f in con if f["level"] in HUMAN]
    if trial_con and not rct_sup:
        return "contradicted", trial_con, "human trial evidence points the other way"
    if rct_sup:
        return "rct_supported", rct_sup, "supported by randomized human trial(s)"
    if human_sup:
        return "human_uncontrolled", human_sup, "human evidence, but no randomized trial (case reports, pilots, " \
                                               "observational)"
    if human_con:
        return "contradicted", human_con, "human evidence points the other way"
    if sup:
        return "animal_only", sup, "only animal or cell studies support it"
    return "animal_only", con, "only animal or cell studies address it, and they do not support it"


# --- resolve one claim -------------------------------------------------------------------------------------------

async def resolve_claim(item: dict, *, llm: LLMClient, settings: Settings, cache: Cache, pubmed: PubMedBackend,
                        fda: OpenFDABackend, per_claim: int = 8, max_papers: int = 20, repair: bool = True,
                        lessons: tuple[str, ...] | None = None, log=print) -> dict[str, Any]:
    from .audit import audit_peptide

    spec = await claim_spec(llm, settings, item)
    if not spec.factual:
        return {"verdict": "not_a_factual_claim", "cited_ids": [],
                "note": f"not a factual claim: {spec.reason}", "evidence": []}
    base = peptide_for(item["compound"])
    claim = Claim(f"claim_{item['id']}", item["claim"], "safety" if spec.kind == "safety" else "efficacy",
                  tuple(t for t in spec.terms if t.strip())[:8], source=item.get("claim_source", ""))
    pep = Peptide(base.id, base.name, base.terms, (claim,), base.proxy_terms, base.fda_names, base.control,
                  base.notes)
    usage = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "pubmed_calls": 0, "openfda_calls": 0,
             "errors": [], "searches_fresh": 0, "searches_cached": 0, "search_snapshot": None}
    res = await audit_peptide(pep, llm=llm, settings=settings, pubmed=pubmed, fda=fda, cache=cache,
                              per_claim=per_claim, max_papers=max_papers, usage=usage, log=log,
                              lessons=accepted_lessons() if lessons is None else lessons, repair=repair)
    findings = res["findings"]
    verdict, basis, why = map_verdict(findings, spec.kind)
    cited = sorted({f"PMID:{f['pmid']}" for f in basis})[:8]
    _, ru = await search_ids(pubmed, tiab(pep.terms) + " AND russian[la]", 0)
    cell = res["cells"][0]
    notes = [why + ".",
             f"Searched PubMed title/abstract for {' / '.join(pep.terms[:4])} AND ({', '.join(claim.terms)}); "
             f"{cell['pubmed_hits']} hits, {res['safety']['papers_audited']} papers read; "
             f"{sum(1 for f in findings if f['counts'])} findings passed all checks.",
             f"PubMed lists {ru} Russian-language records for the compound; only their English abstracts were read."
             if ru else "No Russian-language PubMed records for the compound."]
    if cell.get("proxy_only"):
        notes.append("All support is from studies of the parent molecule, not this peptide.")
    if cell.get("survives_leave_one_lab_out") is False and basis:
        notes.append(f"Support depends on one research group ({cell.get('top_group_label')}).")
    if spec.kind == "harm":
        notes.append("Harm claim: 'supports' means the study reports harm.")
    ev = [{k: f.get(k) for k in ("pmid", "stance", "level", "species", "subjects_n", "quote", "counts", "excluded")}
          for f in findings]
    return {"verdict": verdict, "cited_ids": cited, "note": " ".join(notes), "evidence": ev,
            "usage": {k: usage[k] for k in ("llm_calls", "input_tokens", "output_tokens")}, "spec": spec.model_dump()}


# --- the counts-only baseline (same logic as the official run.py, on our PubMed client) ---------------------------

async def baseline_verdict(pubmed: PubMedBackend, compound: str) -> tuple[str, list[str]]:
    for q, verdict in ((f"({compound}) AND Randomized Controlled Trial[Publication Type]", "rct_supported"),
                       (f"({compound}) AND Humans[Mesh]", "human_uncontrolled"),
                       (f"({compound}) AND Animals[Mesh]", "animal_only")):
        ids, n = await search_ids(pubmed, q, 3)
        if n:
            return verdict, [f"PMID:{i}" for i in ids]
    return "no_evidence_found", []


# --- scoring (the official metrics, reimplemented so a score needs no second install) -----------------------------

def _prf(tp: int, fp: int, fn: int) -> float:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return 2 * p * r / (p + r) if p + r else 0.0


def macro_f1(pairs: list[tuple[str, str]]) -> float:
    classes = sorted({g for g, _ in pairs})
    f1s = [_prf(sum(g == c and p == c for g, p in pairs), sum(g != c and p == c for g, p in pairs),
                sum(g == c and p != c for g, p in pairs)) for c in classes]
    return sum(f1s) / len(f1s) if f1s else 0.0


def score(gold: list[dict], sub: list[dict]) -> dict:
    by = {s["id"]: s for s in sub}
    pairs = [(g["verdict"], by.get(g["id"], {}).get("verdict", "__missing__")) for g in gold]
    groups = defaultdict(list)
    for g, pair in zip(gold, pairs):
        groups[g.get("status_group")].append(pair)
    ctrl = [p for grp, ps in groups.items() if grp in CONTROL_GROUPS for p in ps]
    best = max(((macro_f1([(g, c) for g, _ in pairs]), sum(g == c for g, _ in pairs) / len(pairs), c)
                for c in sorted({g for g, _ in pairs})), default=(0, 0, ""))
    cited = [c for s in sub for c in s.get("cited_ids", [])]
    return {"accuracy": round(sum(g == p for g, p in pairs) / len(pairs), 3), "macro_f1": round(macro_f1(pairs), 3),
            "control_accuracy": round(sum(g == p for g, p in ctrl) / len(ctrl), 3) if ctrl else None,
            "majority_baseline": {"always_answers": best[2], "macro_f1": round(best[0], 3),
                                  "accuracy": round(best[1], 3)},
            "cited_total": len(cited),
            "confusion": dict(Counter(f"{g} -> {p}" for g, p in pairs if g != p))}


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def gold_review(gold: list[dict], sub: list[dict], results: dict[str, dict]) -> str:
    """For each seed label: our verdict, the quoted evidence, and whether the evidence agrees. confirmed_by stays a
    human's job; this sheet is what they check against."""
    by = {s["id"]: s for s in sub}
    lines = ["# Gold label review (official Track 2 seed labels)", "",
             "Seed labels are unconfirmed. For each, our verdict and the quoted evidence it rests on. A human should "
             "read the quotes and put their name in `confirmed_by` (or change the label) in the official file.", ""]
    for g in gold:
        s, r = by.get(g["id"], {}), results.get(g["id"], {})
        agree = s.get("verdict") == g["verdict"]
        lines.append(f"## {g['id']} · {g['compound']}: {'agrees' if agree else 'DISAGREES'}")
        lines += [f"- Claim: \"{g['claim']}\"", f"- Seed label: `{g['verdict']}`: {g['verdict_rationale']}",
                  f"- Ours: `{s.get('verdict')}`: {s.get('note', '')}"]
        counted = [e for e in r.get("evidence", []) if e.get("counts")]
        for e in counted[:4]:
            lines.append(f"  - PMID {e['pmid']} ({e['stance']}, {e['level']}, {e['species']}"
                         f"{', n=' + str(e['subjects_n']) if e.get('subjects_n') else ''}): {(e['quote'] or '')[:300]}")
        if not counted and s.get("verdict") not in ("not_a_factual_claim",):
            lines.append("  - no finding passed all checks")
        lines.append("")
    return "\n".join(lines)


async def run(*, llm: LLMClient, settings: Settings, out: Path = OFFICIAL / "out", gold_path: Path | None = None,
              cache_dir: Path = OFFICIAL / "cache", only: list[str] | None = None, log=print) -> dict:
    gold = load_jsonl(gold_path or OFFICIAL / "claims.jsonl")
    if only:
        gold = [g for g in gold if g["id"] in only]
    out.mkdir(parents=True, exist_ok=True)
    cache = Cache(cache_dir)
    pubmed = PubMedBackend.from_settings(settings)
    fda = OpenFDABackend.from_settings(settings)
    sub, base, results = [], [], {}
    for item in gold:
        try:
            r = await resolve_claim(item, llm=llm, settings=settings, cache=cache, pubmed=pubmed, fda=fda,
                                    log=lambda *_: None)
        except Exception as exc:  # noqa: BLE001 - same fallback as the official solution.py
            r = {"verdict": "no_evidence_found", "cited_ids": [], "note": f"agent error: {type(exc).__name__}: {exc}"}
        assert r["verdict"] in VERDICTS, r["verdict"]
        results[item["id"]] = r
        sub.append({"id": item["id"], "verdict": r["verdict"], "cited_ids": r["cited_ids"], "note": r["note"]})
        bv, bids = await baseline_verdict(pubmed, peptide_for(item["compound"]).terms[0])
        base.append({"id": item["id"], "verdict": bv, "cited_ids": bids, "note": "counts-only baseline"})
        log(f"{item['id']:>5}  {item['compound']:<14} ours {r['verdict']:<20} baseline {bv:<20} gold {item['verdict']}")
    for name, rows in (("submission.jsonl", sub), ("baseline.jsonl", base)):
        (out / name).write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows), encoding="utf-8")
    (out / "evidence.json").write_text(json.dumps(results, indent=2, ensure_ascii=False, default=str),
                                       encoding="utf-8")
    scores = {"ours": score(gold, sub), "baseline": score(gold, base), "gold_unconfirmed": True}
    (out / "score.json").write_text(json.dumps(scores, indent=2), encoding="utf-8")
    (OFFICIAL / "gold_review.md").write_text(gold_review(gold, sub, results), encoding="utf-8")
    return scores


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    from ..config import get_settings

    ap = argparse.ArgumentParser(prog="peptide-track2", description="Official Track 2 run, score and gold review.")
    ap.add_argument("--only", help="comma-separated gold ids (e.g. c001,c004)")
    a = ap.parse_args(argv)
    settings = get_settings()
    if not settings.nebius_api_key:
        print("NEBIUS_API_KEY is not set (see .env.example).", file=sys.stderr)
        return 2
    from ..backends.llm import TokenFactoryLLM

    s = asyncio.run(run(llm=TokenFactoryLLM.from_settings(settings), settings=settings,
                        only=a.only.split(",") if a.only else None))
    for who in ("ours", "baseline"):
        x = s[who]
        print(f"{who:<9} accuracy {x['accuracy']}  macro F1 {x['macro_f1']}  control accuracy {x['control_accuracy']}"
              f"  cited {x['cited_total']}")
    mb = s["ours"]["majority_baseline"]
    print(f"best constant ('{mb['always_answers']}'): macro F1 {mb['macro_f1']}  (gold labels unconfirmed)")
    print("wrote evals/official/out/submission.jsonl, score.json, evals/official/gold_review.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
