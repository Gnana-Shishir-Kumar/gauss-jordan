# Official hack data (vendored)

`compounds.csv` and `claims.jsonl` are copied unchanged from
[sergeicu/peptide-evidence-hack](https://github.com/sergeicu/peptide-evidence-hack) (`data/compounds.csv`,
`data/gold/claims.jsonl`), MIT License, Copyright (c) 2026 Sundai Foundation.

The gold labels are seed labels: every `confirmed_by` is null, and checking them is part of the task.
Our review of each label, from the quoted evidence, is in `gold_review.md` (written by `peptide-track2`).
