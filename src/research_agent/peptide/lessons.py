"""Lessons ledger: what the extraction step has learned, kept as reviewable files in the repo.

  evals/peptide/lessons.json   the accepted lessons, injected into every extraction prompt (see extract.extract_system)
  evals/peptide/ledger.jsonl   every candidate ever proposed, with the eval scores before/after and the decision

A lesson is only ever added by `peptide-eval learn`, and only when it improves the labelled eval (evaluate.py) without
lowering the held-out half. So the prompt cannot silently grow: every line in lessons.json has a measured reason.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from ..backends.llm import LLMClient
from ..config import Settings

MAX_LESSONS = 8
_PMID = re.compile(r"\b\d{5,9}\b")


def ledger_dir() -> Path:
    return Path(os.environ.get("PEPTIDE_LESSONS_DIR") or "evals/peptide")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load(root: Path | None = None) -> list[dict]:
    p = (root or ledger_dir()) / "lessons.json"
    if not p.is_file():
        return []
    return list(json.loads(p.read_text(encoding="utf-8")).get("lessons") or [])


def accepted_lessons(root: Path | None = None) -> tuple[str, ...]:
    return tuple(x["text"] for x in load(root) if x.get("text"))


def save(lessons: list[dict], root: Path | None = None) -> None:
    root = root or ledger_dir()
    root.mkdir(parents=True, exist_ok=True)
    (root / "lessons.json").write_text(json.dumps({"lessons": lessons}, indent=2, ensure_ascii=False) + "\n",
                                       encoding="utf-8")


def log_candidate(entry: dict, root: Path | None = None) -> None:
    root = root or ledger_dir()
    root.mkdir(parents=True, exist_ok=True)
    with (root / "ledger.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": _now(), **entry}, ensure_ascii=False) + "\n")


def history(root: Path | None = None) -> list[dict]:
    p = (root or ledger_dir()) / "ledger.jsonl"
    if not p.is_file():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


class Proposed(BaseModel):
    lessons: list[str] = Field(default_factory=list)

    @field_validator("lessons", mode="before")
    @classmethod
    def _l(cls, v):
        return [str(x.get("text") if isinstance(x, dict) else x) for x in (v or [])]


PROPOSE_SYSTEM = """You improve the instructions of a step that extracts findings from research abstracts about
peptides. You get cases where its output disagreed with a human label, with the abstract sentences, what it extracted,
and what was expected.

Write at most 3 lessons that would have prevented these errors. Each lesson:
- is ONE sentence, an instruction for the extraction step, general enough to apply to other papers and peptides;
- never names a specific paper, PMID, peptide, author or number from the cases;
- does not repeat a lesson in the existing list, and does not contradict the extraction rules;
- addresses a pattern seen in at least one case (cite nothing; just state the rule).
If the errors have no general pattern, return fewer lessons or none.

Reply with only JSON: {"lessons": ["...", "..."]}"""


def _case_text(case: dict) -> str:
    return (f"- Peptide {case['peptide']}, claim '{case['claim_id']}'. Extracted: evidence={case['got_evidence']}, "
            f"stance={case['got_stance']}, level={case['got_level']}, basis={case.get('got_basis')}, "
            f"peptide_alone={case.get('got_alone')}. Expected: evidence={case['evidence']}"
            + (f", stance in {case['stance_in']}, level in {case['level_in']}" if case["evidence"] else "")
            + f". Why: {case['why']}.\n  Abstract: {case.get('sentences', '')[:1500]}")


async def propose(llm: LLMClient, settings: Settings, cases: list[dict], existing: tuple[str, ...]) -> list[str]:
    if not cases:
        return []
    user = ("Existing lessons:\n" + ("\n".join(f"- {t}" for t in existing) or "(none)")
            + "\n\nCases where extraction disagreed with the label:\n" + "\n".join(_case_text(c) for c in cases[:12]))
    res = await llm.complete_json(model=settings.models.strong, system=PROPOSE_SYSTEM, user=user, schema=Proposed)
    out = []
    seen = {t.lower() for t in existing}
    for t in res.data.lessons[:3]:
        t = " ".join(t.split())
        if 20 <= len(t) <= 400 and not _PMID.search(t) and t.lower() not in seen:
            out.append(t)
            seen.add(t.lower())
    return out
