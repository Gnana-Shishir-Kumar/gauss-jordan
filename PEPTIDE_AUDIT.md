# Peptide claim atlas: claims vs evidence

> Sundai hack · Peptides: Claims vs Evidence. Built on the Gauss research agent (same PubMed/openFDA backends, sentence splitter, untrusted-data rules and Token Factory client). Research audit, not medical or dosing advice.

**One line:** paste a vendor page or forum post about a peptide. You get each claim traced to PubMed abstracts, with species, n, dose and route, three verification checks per finding, a verdict computed in code, a leave-one-lab-out test, and the FAERS/FDA safety record, all in one clickable HTML atlas.

## Tracks covered

| Track | What the atlas shows |
|---|---|
| **Claim to source** (main) | Each claim gets a verdict: *No primary source* / *Reviews only* / *Cells only* / *Animal only* / *Limited human* / *Supported in humans* / *Contradicted*. Each verdict links to quoted sentences (PMID + sentence number). |
| **Evidence graph** | Per finding: species, n, dose, route and evidence level (set in code from publication type, MeSH and species). Research groups are author clusters; the lab chart shows how much of each peptide's literature comes from one group. |
| **Safety record** | Drugs@FDA approval, FAERS report count and top reactions (openFDA), PubMed case reports, and adverse events quoted in findings. Zero FAERS reports for an unapproved peptide is labeled *no surveillance*, not *safe*. |
| Prediction checks | Not covered: that track is about ML on peptide sequences, not literature. |

## Lessons carried over from the Target Atlas

The gut microbiome atlas (SundaiHack137) found that 194 pathways passed FDR, but only 9 replicated across cohorts. This atlas reuses that idea:

- **Leave-one-study-out → leave-one-lab-out.** Every finding from the group behind the most support is dropped and the verdict recomputed. ⚑ marks claims that get weaker. A claim that only one lab supports looks significant without being replicated.
- **The model doesn't decide the verdict.** The model extracts findings with sentence citations. Code sets evidence levels, counts groups, converts doses (body-surface-area HED, FDA 2005 Km factors) and decides verdicts. A rat study can never count as human evidence.
- **The artifact is the product.** `atlas.html` is self-contained. Click any cell to see every quote, sentence ID and check its verdict rests on.
- **A data contract.** `cells.csv` / `findings.csv` / `groups.csv` / `safety.csv`; the atlas is built from them alone (`--atlas-only`).
- **Controls.** Semaglutide is the positive control (approved, large RCTs). ZX-P11 is a fictional negative control; every claim should come back with no primary source.

## Pipeline

```
claims (catalog, or extracted from a vendor URL / pasted text)
  → PubMed per claim: names AND claim terms, primary studies first (reviews excluded), + a few any-type hits
  → records: title, abstract (numbered sentences), publication types, MeSH, authors, affiliations
  → research groups: papers sharing a senior author or ≥2 co-authors (connected components)
  → FAST model, one call per paper: stance / species / n / dose / route / adverse events + cited sentence numbers
  → gate 1 numbers (code): n and dose must appear in the cited sentences, else blanked
  → gate 2 citations (code): cited sentence numbers must exist
  → gate 3 entailment (FAST model): the cited sentences must state the extracted finding
  → verdict + leave-one-lab-out + dose HED (code)
  → Drugs@FDA, FAERS, PubMed case reports
  → CSV contract → atlas.html
```

## Run

```powershell
uv run peptide-audit
uv run peptide-audit --peptides bpc-157 --claims-url https://example.com/bpc-157 --out results/peptide-vendor
uv run peptide-audit --atlas-only
uv run pytest tests/test_peptide.py
```

A Claude Code skill (`.claude/skills/peptide-audit`) wraps the CLI and how to report results.

## Limits

Abstracts only (full text, figures and supplements are not read). PubMed only. Author clustering is a heuristic, deliberately conservative (it can only make evidence look *less* independent). Papers are capped per claim. Model outputs are checked but can still be wrong, so every verdict links to its quotes.
