"""Dose parsing and animal-to-human conversion, in code.

Human equivalent dose uses body-surface-area scaling (FDA 2005 guidance, "Estimating the Maximum Safe Starting Dose"):
HED (mg/kg) = animal dose (mg/kg) x (animal Km / human Km). This answers "what would the animal dose correspond to",
nothing more. It is not a dosing recommendation, and the atlas says so.
"""

from __future__ import annotations

import re

KM = {"mouse": 3.0, "rat": 6.0, "rabbit": 12.0, "monkey": 12.0, "dog": 20.0, "pig": 35.0, "human": 37.0}
HUMAN_KG = 70.0
_UNIT_TO_MG = {"ng": 1e-6, "µg": 1e-3, "ug": 1e-3, "mcg": 1e-3, "μg": 1e-3, "mg": 1.0, "g": 1000.0}
_PER_KG = re.compile(r"(\d+(?:[.,]\d+)?)\s*(ng|µg|μg|ug|mcg|mg|g)\s*/\s*kg", re.I)
_ABS = re.compile(r"(\d+(?:[.,]\d+)?)\s*(ng|µg|μg|ug|mcg|mg)\b(?!\s*/\s*kg)", re.I)


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def per_kg_mg(dose: str) -> float | None:
    """First per-kg dose in the text, in mg/kg."""
    m = _PER_KG.search(dose or "")
    return _num(m.group(1)) * _UNIT_TO_MG[m.group(2).lower()] if m else None


def absolute_mg(dose: str) -> float | None:
    m = _ABS.search(dose or "")
    return _num(m.group(1)) * _UNIT_TO_MG[m.group(2).lower()] if m else None


def hed_mg_per_kg(dose: str, species: str) -> float | None:
    mgkg = per_kg_mg(dose)
    km = KM.get(species)
    if mgkg is None or km is None:
        return None
    return mgkg * km / KM["human"]


def hed_total_mcg(dose: str, species: str) -> float | None:
    """HED for a 70 kg adult, in micrograms per administration."""
    h = hed_mg_per_kg(dose, species)
    return float(f"{h * HUMAN_KG * 1000:.4g}") if h is not None else None


def claimed_mcg(claimed: str) -> float | None:
    mg = absolute_mg(claimed)
    return mg * 1000 if mg is not None else None


_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_WORD_NUM = re.compile(
    r"\b(?:(" + "|".join(_TENS) + r")(?:[- ](" + "|".join(w for w in _UNITS if 0 < _UNITS[w] < 10) + r"))?"
    r"|(" + "|".join(_UNITS) + r"))\b", re.I)
_THOUSANDS = re.compile(r"\b\d{1,3}(?:,\d{3})+\b(?![.,]\d)")


def _words_to_digits(text: str) -> str:
    """'Twenty-four rats' -> '24 rats'. Abstracts often spell out counts below 100."""
    def rep(m: re.Match) -> str:
        if m.group(3):
            return str(_UNITS[m.group(3).lower()])
        return str(_TENS[m.group(1).lower()] + (_UNITS[m.group(2).lower()] if m.group(2) else 0))
    return _WORD_NUM.sub(rep, text)


def numbers_in(text: str) -> set[str]:
    """Numbers in the text, normalized: '18,918' -> '18918' (thousands), '0,5' -> '0.5' (decimal comma),
    'twenty-four' -> '24', trailing zeros dropped ('2.40' -> '2.4')."""
    t = _THOUSANDS.sub(lambda m: m.group(0).replace(",", ""), _words_to_digits(text or ""))
    return {n.replace(",", ".").rstrip("0").rstrip(".") if "." in n.replace(",", ".") else n
            for n in re.findall(r"\d+(?:[.,]\d+)?", t)}


def number_present(value: str | int | float | None, text: str) -> bool:
    """Gate 1 helper: the number the model reported appears in the cited text."""
    if value in (None, ""):
        return True
    found = numbers_in(text)
    return all(n in found for n in numbers_in(str(value)))
