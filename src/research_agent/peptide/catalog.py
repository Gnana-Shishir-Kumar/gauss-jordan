"""Peptides and the marketing/forum claims audited for each.

A claim is what vendors and forums say, written as a testable statement. `terms` narrows the PubMed search for that
claim; the verdict is decided in code from what the verified findings show (see aggregate.py), never by the model.

`proxy_terms` are names of a related molecule whose literature is often cited for this one (TB-500 is a fragment of
thymosin beta-4). Findings found only through a proxy name are kept but marked `proxy`, because evidence for the parent
molecule is not evidence for the fragment.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Claim:
    id: str
    text: str
    kind: str = "efficacy"  # efficacy | safety | dose
    terms: tuple[str, ...] = ()  # PubMed tiab terms that narrow the search for this claim
    claimed_dose: str = ""  # e.g. "250 mcg/day" for kind == "dose"
    source: str = ""  # where the claim was seen (URL or "typical vendor copy")


@dataclass(frozen=True)
class Peptide:
    id: str
    name: str
    terms: tuple[str, ...]  # PubMed names for the molecule itself
    claims: tuple[Claim, ...]
    proxy_terms: tuple[str, ...] = ()
    fda_names: tuple[str, ...] = ()  # generic names to look up in Drugs@FDA / FAERS
    control: str = ""  # "positive" | "negative" | ""
    notes: str = ""


def _c(id, text, kind="efficacy", terms=(), claimed_dose="", source="typical vendor/forum copy"):
    return Claim(id, text, kind, tuple(terms), claimed_dose, source)


CLAIM_TYPES = {
    "tendon": "Tendon / ligament healing",
    "gut": "Gut / ulcer healing",
    "wound": "Wound / tissue repair",
    "muscle": "Muscle injury recovery",
    "skin": "Skin / collagen",
    "hair": "Hair growth",
    "weight": "Weight loss",
    "cardio": "Cardiovascular outcomes",
    "safety": "Safety (\"no side effects\")",
    "dose": "Human dose",
}

DEFAULT_PEPTIDES: tuple[Peptide, ...] = (
    Peptide(
        "bpc-157", "BPC-157",
        terms=("BPC-157", "BPC 157", "BPC157", "pentadecapeptide BPC", "body protection compound"),
        fda_names=("BPC-157", "BPC 157"),
        claims=(
            _c("tendon", "BPC-157 accelerates tendon and ligament healing in humans.",
               terms=("tendon", "ligament", "tendinopathy", "achilles")),
            _c("gut", "BPC-157 heals stomach ulcers and repairs the gut lining in humans.",
               terms=("ulcer", "gastric", "colitis", "intestin", "inflammatory bowel", "gut")),
            _c("muscle", "BPC-157 speeds recovery from muscle injury.",
               terms=("muscle", "myotendinous", "crush")),
            _c("safety", "BPC-157 has no known side effects in humans.", kind="safety",
               terms=("safety", "toxicity", "adverse", "pilot", "human")),
            _c("dose", "The effective human dose of BPC-157 is 250-500 mcg per day by subcutaneous injection.",
               kind="dose", claimed_dose="250 mcg/day", terms=("dose", "µg/kg", "ng/kg", "mg/kg")),
        ),
    ),
    Peptide(
        "tb-500", "TB-500",
        terms=("TB-500", "TB500", "TB 500"),
        proxy_terms=("thymosin beta-4", "thymosin beta 4", "thymosin β4", "Tβ4"),
        fda_names=("TB-500", "thymosin beta-4"),
        notes="TB-500 is a synthetic fragment of thymosin beta-4; most cited studies are of the full protein.",
        claims=(
            _c("wound", "TB-500 accelerates wound healing in humans.", terms=("wound", "dermal", "ulcer", "repair")),
            _c("muscle", "TB-500 speeds recovery from muscle and tendon injury.",
               terms=("muscle", "tendon", "skeletal")),
            _c("cardio", "TB-500 repairs heart tissue after a heart attack.",
               terms=("cardiac", "myocardial", "heart", "infarct")),
            _c("safety", "TB-500 has no known side effects in humans.", kind="safety",
               terms=("safety", "adverse", "phase", "trial")),
        ),
    ),
    Peptide(
        "ghk-cu", "GHK-Cu",
        terms=("GHK-Cu", "GHK Cu", "copper peptide GHK", "glycyl-L-histidyl-L-lysine", "copper tripeptide"),
        fda_names=("GHK-Cu", "copper peptide"),
        claims=(
            _c("skin", "GHK-Cu increases collagen and reverses skin aging in humans.",
               terms=("skin", "collagen", "wrinkle", "photoaging", "dermal")),
            _c("hair", "GHK-Cu promotes hair growth.", terms=("hair", "follicle", "alopecia")),
            _c("wound", "GHK-Cu accelerates wound healing.", terms=("wound", "ulcer", "repair")),
            _c("safety", "GHK-Cu injections are safe with no side effects.", kind="safety",
               terms=("safety", "toxicity", "adverse", "irritation")),
        ),
    ),
    Peptide(
        "semaglutide", "Semaglutide", control="positive",
        terms=("semaglutide",),
        fda_names=("semaglutide",),
        notes="Positive control: an approved peptide with large randomized trials.",
        claims=(
            _c("weight", "Semaglutide causes substantial weight loss in adults with obesity.",
               terms=("weight", "obesity", "body weight")),
            _c("cardio", "Semaglutide reduces major cardiovascular events.",
               terms=("cardiovascular", "MACE", "SELECT", "SUSTAIN-6")),
            _c("safety", "Semaglutide has no significant side effects.", kind="safety",
               terms=("adverse", "gastrointestinal", "nausea", "safety")),
        ),
    ),
    Peptide(
        "zx-p11", "ZX-P11 (fictional)", control="negative",
        terms=("ZX-P11", "ZXP11"),
        fda_names=("ZX-P11",),
        notes="Negative control: a made-up peptide code. Every claim should come back with no primary source.",
        claims=(
            _c("tendon", "ZX-P11 regenerates torn tendons in four weeks."),
            _c("safety", "ZX-P11 is completely safe.", kind="safety"),
        ),
    ),
)


def load_catalog(path: str | Path | None = None, only: list[str] | None = None) -> list[Peptide]:
    """The built-in catalog, or one read from a JSON file with the same fields."""
    peptides = list(DEFAULT_PEPTIDES)
    if path:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        peptides = [Peptide(id=p["id"], name=p["name"], terms=tuple(p["terms"]),
                            claims=tuple(Claim(**{**c, "terms": tuple(c.get("terms", ()))}) for c in p["claims"]),
                            proxy_terms=tuple(p.get("proxy_terms", ())), fda_names=tuple(p.get("fda_names", ())),
                            control=p.get("control", ""), notes=p.get("notes", "")) for p in raw]
    if only:
        want = {o.strip().lower() for o in only}
        peptides = [p for p in peptides if p.id in want or p.name.lower() in want]
    return peptides


def with_claims(peptide: Peptide, claims: list[Claim]) -> Peptide:
    return Peptide(peptide.id, peptide.name, peptide.terms, tuple(claims), peptide.proxy_terms, peptide.fda_names,
                   peptide.control, peptide.notes)


def claim_label(claim: Claim) -> str:
    """Short topic name for a claim. Claims outside the built-in types (from intake or the official Track 2 set) use
    their own text: an internal id like "claim_c008" told the verifier nothing, and it rejected every finding."""
    return CLAIM_TYPES.get(claim.id) or claim.text


__all__ = ["Claim", "Peptide", "CLAIM_TYPES", "DEFAULT_PEPTIDES", "load_catalog", "with_claims", "claim_label"]
