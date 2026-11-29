"""Verdict per (peptide, claim), decided in code from verified findings.

Only findings that passed gate 2 (cited sentences exist) and gate 3 (entailment = supported) count. Then:
  no counted finding                                  -> no_primary_source
  human trial/RCT contradicts and no human trial supports -> contradicted
  best supporting human trial/RCT, >= 2 groups        -> supported_human
  best supporting level is any human level            -> limited_human
  best supporting level animal                        -> animal_only
  best supporting level in vitro                      -> in_vitro_only
  only reviews                                        -> review_only
Leave-one-lab-out: drop every finding from the group with the most supporting findings and recompute. A claim
"survives" if its verdict does not get weaker. This is the replication filter from the Target Atlas, applied to labs.
"""

from __future__ import annotations

from collections import Counter

from .catalog import Claim, Peptide
from .dose import claimed_mcg, hed_total_mcg
from .levels import HUMAN, LABELS, RANK

VERDICTS = ("no_primary_source", "review_only", "in_vitro_only", "animal_only", "limited_human", "contradicted",
            "supported_human")
VERDICT_LABELS = {
    "no_primary_source": "No primary source",
    "review_only": "Reviews only",
    "in_vitro_only": "Cells only",
    "animal_only": "Animal only",
    "limited_human": "Limited human",
    "contradicted": "Contradicted",
    "supported_human": "Supported in humans",
}
# Strength for leave-one-lab-out ("got weaker?"). Contradicted is a strong finding, not a weak one.
STRENGTH = {"no_primary_source": 0, "review_only": 1, "in_vitro_only": 2, "animal_only": 3, "limited_human": 4,
            "contradicted": 5, "supported_human": 5}
_TRIALS = {"human_trial", "human_rct"}


def verdict(rows: list[dict]) -> tuple[str, str]:
    counted = [r for r in rows if r["counts"]]
    if not counted:
        return "no_primary_source", "none"
    # Reviews restate other papers: they can make a cell "review_only", never support or contradict it.
    primary = [r for r in counted if r["level"] != "review"]
    if not primary:
        return "review_only", "review"
    sup = [r for r in primary if r["stance"] == "supports"]
    con = [r for r in primary if r["stance"] in ("contradicts", "no_effect")]
    human_trial_sup = [r for r in sup if r["level"] in _TRIALS]
    human_trial_con = [r for r in con if r["level"] in _TRIALS]
    best = max((r["level"] for r in sup), key=lambda lv: RANK[lv], default="none")
    if human_trial_con and not human_trial_sup:
        return "contradicted", best
    if human_trial_sup and len({r["group"] for r in human_trial_sup}) >= 2:
        return "supported_human", best
    if best in HUMAN:
        return "limited_human", best
    if best == "animal":
        return "animal_only", best
    if best == "in_vitro":
        return "in_vitro_only", best
    return "contradicted", best  # no support, only tested-and-not-found, in whatever species was studied


def cell(peptide: Peptide, claim: Claim, rows: list[dict], groups: dict[str, dict], total_hits: int) -> dict:
    v, best = verdict(rows)
    counted = [r for r in rows if r["counts"]]
    primary = [r for r in counted if r["level"] != "review"]
    sup = [r for r in primary if r["stance"] == "supports"]
    con = [r for r in primary if r["stance"] in ("contradicts", "no_effect")]
    g_sup = Counter(r["group"] for r in sup)
    top_group, top_n = (g_sup.most_common(1)[0] if g_sup else ("", 0))
    if top_group:
        v_lolo, _ = verdict([r for r in rows if r["group"] != top_group])
        survives = STRENGTH[v_lolo] >= STRENGTH[v]
    else:
        v_lolo, survives = v, True
    human_n = sum(r["subjects_n"] or 0 for r in sup if r["level"] in HUMAN)
    animal_n = sum(r["subjects_n"] or 0 for r in sup if r["level"] == "animal")
    species = Counter(r["species"] for r in sup)
    out = {
        "peptide": peptide.id, "peptide_name": peptide.name, "claim_id": claim.id, "claim": claim.text,
        "claim_kind": claim.kind, "control": peptide.control, "verdict": v, "verdict_label": VERDICT_LABELS[v],
        "best_level": best, "best_level_label": LABELS.get(best, best), "n_supporting": len(sup),
        "n_contradicting": len(con), "n_reviews": len(counted) - len(primary), "n_findings_unverified": len([r for r in rows if not r["counts"]]),
        "n_groups_supporting": len(g_sup), "top_group": top_group,
        "top_group_label": groups.get(top_group, {}).get("label", ""),
        "top_group_share": round(top_n / len(sup), 3) if sup else None,
        "verdict_without_top_group": v_lolo, "survives_leave_one_lab_out": survives,
        "human_subjects_supporting": human_n, "animal_subjects_supporting": animal_n,
        "species_supporting": "; ".join(f"{k} ({n})" for k, n in species.most_common()),
        "proxy_only": bool(sup) and all(r["matched_via"] == "proxy" for r in sup),
        "pubmed_hits": total_hits,
        "claimed_dose": claim.claimed_dose, "claimed_dose_mcg": claimed_mcg(claim.claimed_dose),
        "animal_hed_mcg_min": None, "animal_hed_mcg_max": None,
    }
    if claim.kind == "dose":
        heds = [h for r in rows if r["counts"] and r["level"] == "animal"
                for h in [hed_total_mcg(r["dose"], r["species"])] if h is not None]
        if heds:
            out["animal_hed_mcg_min"], out["animal_hed_mcg_max"] = min(heds), max(heds)
    if claim.kind == "safety" and v in ("no_primary_source", "animal_only", "in_vitro_only", "review_only"):
        out["note"] = "No human safety data: absence of reported harm is not evidence of safety."
    elif out["proxy_only"]:
        out["note"] = "All support comes from studies of the parent molecule, not this peptide."
    elif sup and not survives:
        out["note"] = f"Depends on one research group ({out['top_group_label']}); weaker without it."
    else:
        out["note"] = ""
    return out
