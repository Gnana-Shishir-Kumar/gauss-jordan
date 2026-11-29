"""Build atlas.html from the CSV contract alone (cells.csv required; findings, groups, safety, run.json optional).

Same shape as the Target Atlas builder: validate required columns with a clear error, give optional columns neutral
defaults, coerce every value to something json.dumps(allow_nan=False) accepts, and embed the payload in one
self-contained HTML file (no network, no build step). A stranger should be able to click a cell and see every quote,
sentence ID and gate the verdict rests on.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

from .aggregate import VERDICT_LABELS, VERDICTS
from .catalog import CLAIM_TYPES
from .dose import hed_total_mcg
from .levels import LABELS

TEMPLATE = Path(__file__).with_name("atlas_template.html")
REQUIRED_CELL_COLUMNS = ("peptide", "claim_id", "claim", "verdict")
_MISSING = {"", "nan", "none", "null", "na", "n/a", "<na>", "-"}
_BOOL = {"true": True, "false": False}


def _value(v: str):
    if v is None:
        return None
    s = v.strip()
    if s.lower() in _MISSING:
        return None
    if s.lower() in _BOOL:
        return _BOOL[s.lower()]
    try:
        f = float(s)
        if not math.isfinite(f):
            return None
        return int(f) if f.is_integer() and "." not in s and "e" not in s.lower() else f
    except ValueError:
        return s


_TEXT_COLUMNS = {"pmid", "pmids", "claim_id", "peptide", "case_report_pmids", "sentence_ids", "group", "top_group"}


def read_csv(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as fh:
        return [{k: (v.strip() if k in _TEXT_COLUMNS and v is not None else _value(v)) for k, v in row.items()}
                for row in csv.DictReader(fh)]


def prepare_cells(cells: list[dict]) -> list[dict]:
    if not cells:
        raise ValueError("cells.csv is empty or missing: run the audit first")
    missing = [c for c in REQUIRED_CELL_COLUMNS if c not in cells[0]]
    if missing:
        raise ValueError(f"cells.csv is missing required column(s): {', '.join(missing)}")
    bad = sorted({str(c["verdict"]) for c in cells if c["verdict"] not in VERDICTS})
    if bad:
        raise ValueError(f"cells.csv has unknown verdict(s): {', '.join(bad)}")
    return cells


def payload(out_dir: Path) -> dict:
    cells = prepare_cells(read_csv(out_dir / "cells.csv"))
    run = json.loads((out_dir / "run.json").read_text(encoding="utf-8")) if (out_dir / "run.json").is_file() else {}
    peptides, claims = [], []
    for c in cells:
        if c["peptide"] not in [p["id"] for p in peptides]:
            peptides.append({"id": c["peptide"], "name": c.get("peptide_name") or c["peptide"],
                             "control": c.get("control") or ""})
        if c["claim_id"] not in [x["id"] for x in claims]:
            claims.append({"id": c["claim_id"], "label": CLAIM_TYPES.get(c["claim_id"], c["claim_id"])})
    findings = read_csv(out_dir / "findings.csv")
    for f in findings:  # per-finding human-equivalent dose for the evidence graph (animal findings only)
        f["hed_mcg"] = (hed_total_mcg(str(f.get("dose") or ""), str(f.get("species") or ""))
                        if f.get("level") == "animal" and f.get("dose") else None)
    order = list(CLAIM_TYPES)
    claims.sort(key=lambda x: order.index(x["id"]) if x["id"] in order else len(order))
    return {
        "run": run, "peptides": peptides, "claims": claims, "cells": cells,
        "findings": findings, "groups": read_csv(out_dir / "groups.csv"),
        "safety": read_csv(out_dir / "safety.csv"),
        "verdicts": [{"id": v, "label": VERDICT_LABELS[v]} for v in VERDICTS], "levels": LABELS,
    }


def build(out_dir: Path, dest: Path | None = None) -> Path:
    data = payload(out_dir)
    blob = json.dumps(data, allow_nan=False, ensure_ascii=False)
    blob = blob.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    html = TEMPLATE.read_text(encoding="utf-8").replace("__ATLAS_JSON__", blob)
    dest = dest or out_dir / "atlas.html"
    dest.write_text(html, encoding="utf-8")
    return dest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build atlas.html from a peptide audit's CSV files.")
    ap.add_argument("out_dir", nargs="?", default="results/peptide")
    ap.add_argument("--dest")
    a = ap.parse_args(argv)
    p = build(Path(a.out_dir), Path(a.dest) if a.dest else None)
    print(p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
