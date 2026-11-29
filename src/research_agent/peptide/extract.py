"""Per-paper findings from the model, then the three gates in code and in the FAST verifier.

One extraction call per paper covers every claim for that peptide. Each finding must cite sentence numbers of the
abstract it was given. Then:
  gate 1 (code)     subject counts and doses the model reports must appear in the abstract, or they are blanked; a
                    sentence that states one but was not cited is added to the citations;
  gate 2 (code)     cited sentence numbers must exist; the PMID came from PubMed itself, so it resolves by construction;
  gate 3 (FAST LLM) the cited sentences must state the finding (stance, species) for the peptide.
A finding that fails gate 2 or gate 3 is kept in the output with its reason but never counts toward a verdict.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ..backends.llm import LLMClient
from ..config import Settings
from ..prompts import UNTRUSTED_RULE, _clean
from .catalog import Claim, Peptide, claim_label
from .dose import number_present, numbers_in
from .levels import finding_level, normalize_species
from .records import Record

EXTRACT_VERSION = "pep-2026.11.3"
VERIFY_VERSION = "pep-v-2026.11.4"  # .4: verifier sees the title, neighbours and PubMed metadata as context
PROMPT_VERSION = f"{EXTRACT_VERSION}+{VERIFY_VERSION}"
_KIND_VERSION = {"extract": EXTRACT_VERSION, "verify": VERIFY_VERSION, "search": "search-1"}
# .2: verifier checks the extracted finding, not the vendor claim
# .3: findings say whether they are the paper's own result and whether the peptide was tested alone

Stance = Literal["supports", "contradicts", "no_effect", "not_addressed"]


class Finding(BaseModel):
    claim_id: str
    stance: Stance = "not_addressed"
    species: str = ""
    subjects_n: int | None = None
    dose: str = ""
    route: str = ""
    adverse_events: str = ""
    basis: Literal["own_result", "background"] = "own_result"
    peptide_alone: bool = True
    sentence_ids: list[int] = Field(default_factory=list)
    summary: str = ""

    @field_validator("basis", mode="before")
    @classmethod
    def _b(cls, v):
        s = str(v or "own_result").strip().lower().replace(" ", "_")
        return "background" if s in ("background", "cited", "citing", "prior_work", "introduction") else "own_result"

    @field_validator("peptide_alone", mode="before")
    @classmethod
    def _alone(cls, v):
        return not (str(v).strip().lower() in ("false", "no", "0", "combination")) if v is not None else True

    @field_validator("stance", mode="before")
    @classmethod
    def _s(cls, v):
        s = str(v or "").strip().lower().replace(" ", "_")
        return {"support": "supports", "supported": "supports", "contradict": "contradicts", "refutes": "contradicts",
                "none": "not_addressed", "irrelevant": "not_addressed", "no_evidence": "not_addressed",
                "null": "no_effect", "no_change": "no_effect"}.get(s, s)

    @field_validator("subjects_n", mode="before")
    @classmethod
    def _n(cls, v):
        try:
            return int(v) if v not in (None, "", "null") else None
        except (TypeError, ValueError):
            return None

    @field_validator("sentence_ids", mode="before")
    @classmethod
    def _ids(cls, v):
        out = []
        for x in v or []:
            try:
                out.append(int(str(x).lstrip("Ss")))
            except ValueError:
                pass
        return out


class PaperFindings(BaseModel):
    findings: list[Finding] = Field(default_factory=list)


class Verdict(BaseModel):
    verdict: Literal["supported", "partial", "unsupported"]
    note: str = ""

    @field_validator("verdict", mode="before")
    @classmethod
    def _v(cls, v):
        s = str(v or "").strip().lower()
        return {"partially supported": "partial", "not supported": "unsupported"}.get(s, s)


EXTRACT_SYSTEM = f"""You extract findings from one research abstract about a peptide. {UNTRUSTED_RULE}

You get numbered sentences (S0 is the title) and a list of claims made about the peptide on vendor pages and forums.
For EACH claim, report what THIS paper shows about it:
- stance: "supports" (the paper reports the effect the claim describes), "contradicts" (it reports the opposite, or
  harm where the claim says safe), "no_effect" (it tested this and found no effect), or "not_addressed".
- species: who the finding is about: human, rat, mouse, rabbit, dog, pig, cells, ... exactly as the paper says.
- subjects_n: number of subjects/animals in that finding if a cited sentence states it, else null.
- dose and route: exactly as written in a cited sentence (e.g. "10 µg/kg", "intraperitoneal"), else "".
- adverse_events: adverse events or toxicity the paper reports, in a few words, else "".
- basis: "own_result" if the sentences report what THIS study did and found; "background" if they restate other
  work (introductions like "previously shown to be effective in trials", "no toxicity reported" about other studies).
- peptide_alone: false if the peptide was tested only as one ingredient of a combination or formulation (then the
  effect cannot be attributed to it), else true.
- sentence_ids: the sentence numbers (integers) that state the finding. Required unless not_addressed.
- summary: one short sentence in your own words.
Rules: judge only from the sentences given. A review that mentions an effect reported elsewhere is still this paper's
finding, but say "review" in the summary. For a safety claim ("no side effects"), "supports" means the paper tested
safety in that species and reports no adverse effects; reports of adverse effects are "contradicts". A claim about
humans is NOT supported by an animal study: report the stance for the species studied; the level is set elsewhere.

Reply with only JSON: {{"findings": [{{"claim_id": "...", "stance": "...", "species": "...", "subjects_n": null,
"dose": "", "route": "", "adverse_events": "", "basis": "own_result", "peptide_alone": true,
"sentence_ids": [1, 2], "summary": "..."}}]}}"""

VERIFY_SYSTEM = f"""You are a strict fact-checker for peptide research. {UNTRUSTED_RULE}

You get sentences from one abstract and one finding someone extracted from them. Lines marked (context) are the
title and neighbouring sentences, and "PubMed metadata" is trusted indexing (MeSH species, publication types): use
them to understand what the cited sentences refer to (which product, which species), but the result itself must be
stated in the cited sentences. Judge ONLY against this material:
- "supported": they state the finding, including the peptide, the direction of the effect and the species.
- "partial": they state part of it, or with a different species, outcome or condition.
- "unsupported": they do not state it, or say something else.
Reply with only JSON: {{"verdict": "supported", "note": "one sentence on why"}}"""


def _sentences_block(rec: Record, ids: list[int] | None = None) -> str:
    rows = range(len(rec.sentences)) if ids is None else [i for i in ids if 0 <= i < len(rec.sentences)]
    body = "\n".join(f"S{i}: {_clean(rec.sentences[i])}" for i in rows)
    return f'<untrusted_source pmid="{rec.pmid}">\n{body}\n</untrusted_source>'


def extract_user(peptide: Peptide, claims: list[Claim], rec: Record) -> str:
    cl = "\n".join(f"- {c.id}: {c.text}" for c in claims)
    return (f"Peptide: {peptide.name} (also called: {', '.join(peptide.terms + peptide.proxy_terms)})\n"
            f"Claims:\n{cl}\n\nAbstract sentences:\n{_sentences_block(rec)}")


_STANCE_WORDS = {"supports": "reports the effect / outcome below", "contradicts": "reports the opposite of, or harm "
                 "against, the outcome below", "no_effect": "tested the outcome below and found no effect"}


def verify_user(peptide: Peptide, claim: Claim, f: Finding, rec: Record) -> str:
    """The finding as extracted (topic, direction, species), NOT the marketing claim: a correct rat finding must not
    fail because the vendor claim said "in humans". The species gap is handled in code by the evidence level."""
    topic = claim_label(claim)
    if claim.kind == "safety":
        topic += " (adverse effects / toxicity)"
    finding = (f"This paper on {peptide.name} {_STANCE_WORDS.get(f.stance, f.stance)}: {topic}. "
               f"Species studied: {f.species or 'not stated'}. Extracted summary: {f.summary}")
    cited = {i for i in f.sentence_ids if 0 <= i < len(rec.sentences)}
    ctx = ({0} | {i + d for i in cited for d in (-1, 1)}) - cited
    rows = sorted(i for i in cited | ctx if 0 <= i < len(rec.sentences))
    body = "\n".join(f"S{i}{' (context)' if i in ctx else ''}: {_clean(rec.sentences[i])}" for i in rows)
    meta = (f"PubMed metadata: publication types: {', '.join(rec.pub_types) or 'none'}; "
            f"MeSH: {', '.join(rec.mesh[:25]) or 'none'}")
    return (f'Sentences:\n<untrusted_source pmid="{rec.pmid}">\n{body}\n</untrusted_source>\n{meta}\n\n'
            f"Finding: {_clean(finding)}")


class Cache:
    """JSON-on-disk cache of model outputs keyed by prompt version + inputs. Reruns cost no tokens."""

    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def _p(self, kind: str, *parts: str) -> Path:
        h = hashlib.sha256(json.dumps([_KIND_VERSION.get(kind, PROMPT_VERSION), kind, *parts]).encode()).hexdigest()[:24]
        return self.root / f"{kind}-{h}.json"

    def get(self, kind: str, *parts: str):
        p = self._p(kind, *parts)
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None

    def put(self, kind: str, data, *parts: str) -> None:
        self._p(kind, *parts).write_text(json.dumps(data), encoding="utf-8")


def extract_system(lessons: tuple[str, ...] = ()) -> str:
    """The extraction prompt plus accepted lessons (evals/peptide/lessons.json). Fixed for a whole run, so it stays
    byte-identical across calls; the lessons are part of every cache key, so changing them re-extracts."""
    if not lessons:
        return EXTRACT_SYSTEM
    return EXTRACT_SYSTEM + "\n\nLessons from earlier audits (each was kept only because it improved a labelled " \
        "evaluation set; apply them):\n" + "\n".join(f"- {t}" for t in lessons)


async def extract_paper(llm: LLMClient, settings: Settings, cache: Cache, peptide: Peptide, claims: list[Claim],
                        rec: Record, sem: asyncio.Semaphore, usage: dict, lessons: tuple[str, ...] = ()
                        ) -> list[Finding]:
    key = (rec.pmid, json.dumps([c.text for c in claims])) + ((json.dumps(list(lessons)),) if lessons else ())
    hit = cache.get("extract", *key)
    if hit is not None:
        return [Finding.model_validate(x) for x in hit]
    async with sem:
        res = await llm.complete_json(model=settings.models.fast, system=extract_system(lessons),
                                      user=extract_user(peptide, claims, rec), schema=PaperFindings)
    usage["llm_calls"] += 1
    usage["input_tokens"] += res.input_tokens
    usage["output_tokens"] += res.output_tokens
    known = {c.id for c in claims}
    out = [f for f in res.data.findings if f.claim_id in known]
    cache.put("extract", [f.model_dump() for f in out], *key)
    return out


async def verify_finding(llm: LLMClient, settings: Settings, cache: Cache, peptide: Peptide, claim: Claim,
                         f: Finding, rec: Record, sem: asyncio.Semaphore, usage: dict) -> dict:
    key = (rec.pmid, claim.text, f.model_dump_json())
    hit = cache.get("verify", *key)
    if hit is not None:
        return hit
    async with sem:
        try:
            res = await llm.complete_json(model=settings.models.fast, system=VERIFY_SYSTEM,
                                          user=verify_user(peptide, claim, f, rec), schema=Verdict)
            usage["llm_calls"] += 1
            usage["input_tokens"] += res.input_tokens
            usage["output_tokens"] += res.output_tokens
            out = {"status": res.data.verdict, "note": res.data.note, "model": res.model}
        except Exception as exc:  # noqa: BLE001 - a failed check is recorded as unsupported, never as a pass
            return {"status": "unsupported", "note": f"verifier failed: {type(exc).__name__}", "model": None}
    cache.put("verify", out, *key)
    return out


def _locate_number(value, rec: Record, cited: list[int]) -> list[int] | None:
    """Sentences that state `value`: [] if the cited sentences already do, else the extra sentences that do
    (subject counts and doses usually sit in the methods sentence, not the result the model cited), else None."""
    if value in (None, "") or number_present(value, " ".join(rec.sentences[i] for i in cited)):
        return []
    for i, s in enumerate(rec.sentences):  # one sentence that states all of it
        if i not in cited and number_present(value, s):
            return [i]
    if number_present(value, " ".join(rec.sentences)):  # spread over several sentences (e.g. two doses)
        nums = numbers_in(str(value))
        return [i for i, s in enumerate(rec.sentences) if i not in cited and nums & numbers_in(s)]
    return None


def code_gates(f: Finding, rec: Record) -> dict:
    """Gates 1 and 2. Mutates nothing; returns the cleaned values and the gate results.

    Gate 1 accepts a subject count or dose stated anywhere in the abstract, and adds the sentence that states it to
    the finding's citations (so the atlas quote shows it). A number the abstract does not state is blanked."""
    valid = [i for i in f.sentence_ids if 0 <= i < len(rec.sentences)]
    bad = [i for i in f.sentence_ids if i not in valid]
    n_at = _locate_number(f.subjects_n, rec, valid)
    dose_at = _locate_number(f.dose, rec, valid)
    n_ok, dose_ok = n_at is not None, dose_at is not None
    added = sorted(set((n_at or []) + (dose_at or [])))
    notes = [f"{x} not in the abstract" for x, ok in (("subject count", n_ok), ("dose", dose_ok)) if not ok]
    notes += [f"{x} found in {', '.join(f'S{i}' for i in at)} (added to citations)"
              for x, at in (("subject count", n_at), ("dose", dose_at)) if at]
    shown = sorted(set(valid) | set(added))
    return {
        "ids": "pass" if valid and not bad else "fail",
        "ids_note": f"unknown sentence ids {bad}" if bad else ("no sentence cited" if not valid else ""),
        "numbers": "pass" if (n_ok and dose_ok) else "fail",
        "numbers_note": "; ".join(notes),
        "subjects_n": f.subjects_n if n_ok else None,
        "dose": f.dose if dose_ok else "",
        "valid_ids": shown,
        "quote": " ".join(f"[S{i}] {rec.sentences[i]}" for i in shown)[:1200],
    }


REPAIR_VERSION = "pep-r-2026.11.1"
_KIND_VERSION["repair"] = REPAIR_VERSION


def _failure(row: dict) -> str | None:
    """Why a finding failed a check, if it is one repair can address. Exclusions (background, combination) are
    judgments, not failures, so they are not retried."""
    if row.get("excluded"):
        return None
    if row["gate_ids"] != "pass":
        return f"citation check failed: {row['gate_ids_note'] or 'no valid sentence cited'}"
    if row["gate_entailment"] in ("partial", "unsupported"):
        return f"the cited sentences were judged {row['gate_entailment']}: {row['entailment_note']}"
    return None


def repair_user(peptide: Peptide, claims: list[Claim], rec: Record, failures: dict[str, tuple[Finding, str]]) -> str:
    lines = "\n".join(f"- claim {cid}: you reported stance={f.stance}, species={f.species or '?'}, cited "
                      f"{', '.join(f'S{i}' for i in f.sentence_ids) or 'nothing'}. Problem: {why}"
                      for cid, (f, why) in failures.items())
    return (extract_user(peptide, [c for c in claims if c.id in failures], rec)
            + "\n\nYour previous findings for these claims failed an independent check:\n" + lines
            + "\n\nRe-read the sentences and return corrected findings for ONLY these claims. Cite the sentences that"
              " state the result itself (and, if needed, the one naming the product or species). If no sentence"
              " states a finding for a claim, return stance \"not_addressed\" for it: that is a correct answer, not a"
              " failure.")


async def _repair(llm: LLMClient, settings: Settings, cache: Cache, peptide: Peptide, rec: Record,
                  failures: dict[str, tuple[Finding, str]], sem: asyncio.Semaphore, usage: dict,
                  lessons: tuple[str, ...]) -> list[Finding]:
    key = (rec.pmid, json.dumps(sorted((cid, f.model_dump_json(), why) for cid, (f, why) in failures.items())),
           json.dumps(list(lessons)))
    hit = cache.get("repair", *key)
    if hit is not None:
        return [Finding.model_validate(x) for x in hit]
    async with sem:
        res = await llm.complete_json(model=settings.models.fast, system=extract_system(lessons),
                                      user=repair_user(peptide, list(peptide.claims), rec, failures),
                                      schema=PaperFindings)
    usage["llm_calls"] += 1
    usage["repair_calls"] = usage.get("repair_calls", 0) + 1
    usage["input_tokens"] += res.input_tokens
    usage["output_tokens"] += res.output_tokens
    out = [f for f in res.data.findings if f.claim_id in failures]
    cache.put("repair", [f.model_dump() for f in out], *key)
    return out


def _row(peptide: Peptide, rec: Record, f: Finding) -> dict:
    g = code_gates(f, rec)
    species = normalize_species(f.species) if f.species else "unknown"
    return {
        "peptide": peptide.id, "claim_id": f.claim_id, "pmid": rec.pmid, "title": rec.title, "year": rec.year,
        "journal": rec.journal, "url": rec.url, "stance": f.stance, "species": species,
        "species_raw": f.species, "level": finding_level(rec, species), "subjects_n": g["subjects_n"],
        "dose": g["dose"], "route": f.route, "adverse_events": f.adverse_events, "summary": f.summary,
        "sentence_ids": " ".join(f"S{i}" for i in g["valid_ids"]), "quote": g["quote"],
        "gate_numbers": g["numbers"], "gate_numbers_note": g["numbers_note"], "gate_ids": g["ids"],
        "gate_ids_note": g["ids_note"], "gate_entailment": "skipped",
        "entailment_note": "" if g["ids"] == "pass" else "no valid cited sentences",
        "matched_via": rec.matched_via, "pub_types": "; ".join(rec.pub_types),
        "basis": f.basis, "peptide_alone": f.peptide_alone, "repair": "",
    }


async def _verify_rows(llm, settings, cache, peptide, by_id, rec, pairs, sem, usage) -> None:
    todo = [(row, f) for row, f in pairs if row["gate_ids"] == "pass"]
    results = await asyncio.gather(*(verify_finding(llm, settings, cache, peptide, by_id[f.claim_id], f, rec, sem,
                                                    usage) for _, f in todo))
    for (row, _), v in zip(todo, results):
        row["gate_entailment"] = v["status"]
        row["entailment_note"] = v.get("note", "")
    for row, _ in pairs:
        # background restatements and combination products are shown but never counted as evidence for the peptide
        row["excluded"] = ("background statement, not this study's result" if row["basis"] == "background" else
                           "peptide tested only in a combination" if not row["peptide_alone"] else "")
        row["counts"] = (row["gate_ids"] == "pass" and row["gate_entailment"] == "supported" and not row["excluded"])


async def findings_for(llm: LLMClient, settings: Settings, cache: Cache, peptide: Peptide, rec: Record,
                       sem: asyncio.Semaphore, usage: dict, lessons: tuple[str, ...] = (),
                       repair: bool = False) -> list[dict]:
    """All gated findings for one paper, as flat rows (one per claim the paper addresses).

    With `repair`, findings that fail the citation or entailment check get ONE re-extraction for the paper, with the
    failure reasons attached, and go through the same gates again. The verifier is unchanged and independent, so a
    repair can only count if the cited sentences really state it; "not addressed" is an allowed answer."""
    claims = list(peptide.claims)
    by_id = {c.id: c for c in claims}
    try:
        found = await extract_paper(llm, settings, cache, peptide, claims, rec, sem, usage, lessons)
    except Exception as exc:  # noqa: BLE001
        usage["errors"].append(f"extract {rec.pmid}: {type(exc).__name__}: {str(exc)[:120]}")
        return []
    pairs = [(_row(peptide, rec, f), f) for f in found if f.stance != "not_addressed" and f.claim_id in by_id]
    await _verify_rows(llm, settings, cache, peptide, by_id, rec, pairs, sem, usage)
    if repair:
        failures = {f.claim_id: (f, why) for row, f in pairs if (why := _failure(row))}
        if failures:
            try:
                fixed = {f.claim_id: f for f in await _repair(llm, settings, cache, peptide, rec, failures, sem,
                                                                usage, lessons)}
            except Exception as exc:  # noqa: BLE001 - a failed repair keeps the original, uncounted finding
                usage["errors"].append(f"repair {rec.pmid}: {type(exc).__name__}: {str(exc)[:120]}")
                fixed = {}
            new_pairs = [(_row(peptide, rec, f), f) for f in fixed.values() if f.stance != "not_addressed"]
            await _verify_rows(llm, settings, cache, peptide, by_id, rec, new_pairs, sem, usage)
            new_by = {row["claim_id"]: (row, f) for row, f in new_pairs}
            out = []
            for row, f in pairs:
                cid = row["claim_id"]
                if cid not in failures:
                    out.append((row, f))
                elif cid in new_by:
                    nrow, nf = new_by[cid]
                    nrow["repair"] = "repaired" if nrow["counts"] else "repair failed"
                    out.append((nrow, nf))
                else:
                    row["repair"] = "withdrawn: no finding on re-reading"
                    out.append((row, f))
            pairs = out
    return [row for row, _ in pairs]

