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

## Self-improvement: eval gate and lessons ledger

The audit only changes its extraction prompt through measured improvements.

| Piece | File | What it does |
|---|---|---|
| Gold set | `evals/peptide/gold.jsonl` | 33 labelled paper × claim items: should it count as evidence, and if so, which stance and level. Labelled from the abstracts and marked for human review. Split train/test by PMID. |
| Score | `uv run peptide-eval score` | Runs extraction and the three gates on the gold papers. Scoring: 2 points for the count/don't-count call, plus 1 each for stance and level. Reports precision and recall of counted evidence. |
| Gate | `peptide-eval score --gate` | Fails (exit 1) if the score drops more than 0.02 below `evals/peptide/baseline.json`. |
| Invariants | `peptide-eval invariants results/peptide` | Checks that must hold on any run: the fictional control has no source, semaglutide weight loss is supported in humans, nothing excluded is counted, every counted finding quotes valid sentences, and no human level is given to a non-human finding. |
| Lessons ledger | `evals/peptide/lessons.json`, `ledger.jsonl` | `peptide-eval learn` asks the STRONG model for up to 3 general lessons from train-split failures. It re-scores with each one and keeps a lesson only if the total score rises, the held-out test half does not drop, and evidence precision does not drop (a false "supported" is worse than a missed one). Accepted lessons are added to every extraction prompt (and to the cache key); every candidate is logged with its before/after scores. |

Limits: lessons only change the extraction prompt, not the verifier; model calls are not fully deterministic, so small score changes can be noise; the gold labels need a human pass.

First live round (2026-11-29): baseline 0.914 (precision 1.0, recall 0.79). Of 3 proposed lessons, 2 were rejected for lowering the score. The third raised it to 0.933 (recall 0.89) but dropped precision to 0.944 by counting a paper on the body's own thymosin β4 as TB-500 evidence. It was revoked, and the acceptance rule now also requires precision not to drop. All of this is visible in `ledger.jsonl`.

## Running on its own: repair loop and watcher

**Repair loop** (on by default; `--no-repair` turns it off). A finding that fails the citation or entailment check gets one re-extraction for its paper, with the exact failure attached, and then goes through the same independent gates. "Not addressed" is an allowed answer, so the model is never pushed into inventing support. On the eval, repair raised the score from 0.914 to 0.952 (held-out 0.879 → 0.948, recall 0.79 → 0.895) with precision unchanged at 1.0, so it is the default and the baseline.

**Watcher** (`uv run peptide-watch`). One scheduled run:

1. optionally, one learning round (`--learn`);
2. an audit into a staging folder: the pinned papers (cached findings), plus papers *added to PubMed* since the last watch, which are then pinned so they stay in later runs; FDA approval, FAERS and PubMed totals are re-asked every time;
3. invariants and the eval gate on the staged output;
4. a diff against the published run: verdict changes, new counted evidence, leave-one-lab-out changes, and safety changes (a FAERS jump of 10% or more and at least 5 reports is flagged ⚠; new case reports are flagged only for unapproved peptides);
5. **publish only if every check passes**: the previous run is archived in `history/` and the atlas is rebuilt; otherwise the run is **held** and the published atlas is left untouched (exit code 3);
6. optionally (`--discover`, needs Tavily), new vendor claims are listed for approval but never audited automatically;
7. a report in `results/peptide/watch/latest.md`.

`scripts/peptide_watch.ps1` runs it weekly, with a learning round in the first week of each month. The script header has the `schtasks` command to register it.

First live watch (2026-11-29): 16 papers had been added since 2026-11-25. The run took 75 s and 30 model calls, and all checks passed. It also fixed a FAERS double count: BPC-157 went from 48 to the correct 24, because a report matching both "BPC-157" and "BPC 157" had been counted twice. A week with nothing new costs 0 model calls and about 10 s.
