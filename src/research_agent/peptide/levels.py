"""Evidence levels, assigned in code from PubMed publication types, MeSH and the finding's species.

The model reports the species a finding is about (with a cited sentence); everything else here is deterministic, so
the same record always gets the same level and the ranking can be audited.
"""

from __future__ import annotations

import re

from .records import Record

# Ordered weakest to strongest. "none" means no finding at all.
LEVELS = ("none", "review", "in_vitro", "animal", "human_case", "human_observational", "human_trial", "human_rct")
RANK = {lv: i for i, lv in enumerate(LEVELS)}
HUMAN = {"human_case", "human_observational", "human_trial", "human_rct"}
LABELS = {
    "none": "No primary source",
    "review": "Review / opinion only",
    "in_vitro": "In vitro (cells)",
    "animal": "Animal",
    "human_case": "Human case report",
    "human_observational": "Human observational",
    "human_trial": "Human trial (non-randomized)",
    "human_rct": "Human randomized trial",
}

_RCT = {"Randomized Controlled Trial", "Clinical Trial, Phase III", "Clinical Trial, Phase IV", "Equivalence Trial",
        "Pragmatic Clinical Trial"}
_TRIAL = {"Clinical Trial", "Clinical Trial, Phase I", "Clinical Trial, Phase II", "Controlled Clinical Trial",
          "Clinical Study"}
_OBS = {"Observational Study", "Multicenter Study", "Comparative Study"}
_REVIEW = {"Review", "Systematic Review", "Meta-Analysis", "Editorial", "Comment", "Letter", "News",
           "Practice Guideline", "Guideline"}
_ANIMAL_MESH = {"Rats", "Mice", "Rabbits", "Dogs", "Swine", "Rats, Wistar", "Rats, Sprague-Dawley", "Mice, Inbred C57BL",
                "Zebrafish", "Sheep", "Horses", "Cattle", "Disease Models, Animal", "Guinea Pigs", "Primates",
                "Macaca mulatta", "Cats", "Pigs"}

SPECIES = {
    "human": ("human", "humans", "patient", "patients", "volunteer", "participants", "subjects", "men", "women",
              "adults", "people"),
    "rat": ("rat", "rats", "wistar", "sprague"),
    "mouse": ("mouse", "mice", "murine"),
    "rabbit": ("rabbit", "rabbits"),
    "dog": ("dog", "dogs", "canine", "beagle"),
    "pig": ("pig", "pigs", "swine", "porcine", "minipig"),
    "monkey": ("monkey", "monkeys", "macaque", "primate"),
    "horse": ("horse", "horses", "equine"),
    "zebrafish": ("zebrafish",),
    "cells": ("cell", "cells", "in vitro", "culture", "fibroblast", "fibroblasts", "keratinocyte", "cell line"),
}


def normalize_species(text: str) -> str:
    t = (text or "").lower()
    for sp, words in SPECIES.items():
        if any(re.search(rf"\b{re.escape(w)}\b", t) for w in words):
            return sp
    return "unknown"


_REVIEW_TITLE = re.compile(r"\b(systematic review|meta-analys[ie]s|narrative review|scoping review|umbrella review|"
                           r"a review|literature review|review of)\b", re.I)


def record_level(rec: Record) -> str:
    """Level of the paper as a whole, before any finding is read.

    New papers are often not yet indexed (no MeSH, publication type only "Journal Article"), so a review is also
    recognized from its title; otherwise a fresh meta-analysis would be read as a primary human study."""
    pt = set(rec.pub_types)
    mesh = set(rec.mesh)
    if _REVIEW_TITLE.search(rec.title or "") and not pt & (_RCT | _TRIAL):
        return "review"
    if pt & _RCT:
        return "human_rct"
    if pt & _TRIAL:
        return "human_trial"
    if "Case Reports" in pt:
        return "human_case"
    if pt & _REVIEW and not (pt - _REVIEW - {"Journal Article", "Research Support, Non-U.S. Gov't",
                                            "Research Support, N.I.H., Extramural", "English Abstract"}):
        return "review"
    if mesh & _ANIMAL_MESH or "Animals" in mesh and "Humans" not in mesh:
        return "animal"
    if "Humans" in mesh and pt & _OBS:
        return "human_observational"
    if "In Vitro Techniques" in mesh or "Cells, Cultured" in mesh:
        return "in_vitro"
    return "unknown"


def finding_level(rec: Record, species: str) -> str:
    """Level of one finding: the paper's design, bounded by who the finding is actually about."""
    base = record_level(rec)
    sp = normalize_species(species)
    if base == "review":
        return "review"
    if sp == "cells":
        return "in_vitro"
    if sp not in ("human", "unknown"):
        return "animal"
    if sp == "human":
        if base in HUMAN:
            return base
        if base == "animal":
            return "review"  # a human statement inside an animal paper is a restatement of other work
        return "human_observational"
    # species unknown: fall back to the paper level, never above it
    return base if base != "unknown" else "in_vitro"
