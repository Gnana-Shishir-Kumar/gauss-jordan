# Gauss-Jordan Agent

A research agent that never asks you to trust it. Every claim it makes quotes the exact stored sentences it rests on, passes verification checks in code and by an independent model call, and links to its source. Where the evidence isn't there, it says so.

It runs in two modes:

| Mode | Question it answers | Built for | Docs |
|---|---|---|---|
| **Peptide claims vs evidence** | "Is this vendor or forum claim about a peptide backed by real studies, in what species, from how many independent labs, and what is the safety record?" | Sundai hack: *Peptides – Claims vs Evidence* | this README, [PEPTIDE_AUDIT.md](PEPTIDE_AUDIT.md) |
| **Oncology update briefs** | "What has changed for this clinical question since my guideline version?" | ODSC × Nebius hackathon | [docs/ONCOLOGY.md](docs/ONCOLOGY.md) |

**Team:** [@Gnana-Shishir-Kumar](https://github.com/Gnana-Shishir-Kumar) · [@pjsk02](https://github.com/pjsk02) · **Oncology demo video (2:26):** [youtu.be/LE8VsPvydoc](https://youtu.be/LE8VsPvydoc)

Both modes share the same core: Nebius Token Factory models, sentence-level evidence storage, PubMed / openFDA / ClinicalTrials.gov / Crossref backends, untrusted-data handling for web text, and verdicts computed in code rather than by the model.

> **Research audit, not medical or dosing advice.** The peptide mode summarizes what published abstracts do and do not support. Human-equivalent doses are a unit conversion of animal studies, never a recommendation. Zero FAERS reports for an unapproved peptide means no surveillance, not safety.

---

## Results at a glance

**Official hack Track 2** (claim to source, 12 seed claims from [sergeicu/peptide-evidence-hack](https://github.com/sergeicu/peptide-evidence-hack); the seed labels are unconfirmed, so treat the score as provisional):

| | Accuracy | Macro F1 | Control accuracy | Citations |
|---|---|---|---|---|
| **Gauss-Jordan Agent** | **0.75** | **0.678** | 0.75 | 18 PMIDs |
| Official counts-only baseline | 0.333 | 0.162 | 0.75 | 34 PMIDs |
| Best always-the-same-answer guess | 0.25 | 0.067 | | |

The three disagreements look like questions about the seed labels, not agent errors. Each one is written up with quotes in [evals/official/gold_review.md](evals/official/gold_review.md). For example, the AOD-9604 "contradicted" label rests on human trials that appear in neither PubMed nor ClinicalTrials.gov.

**Our own eval** (33 hand-labelled paper × claim items, split train/test by PMID): score **0.952**, held-out **0.948**, evidence **precision 1.0**, recall 0.895.

**Controls behave:** semaglutide weight loss comes out *supported in humans* (randomized trials, with 14 supporting findings from 6 independent research groups), and the fictional peptide ZX-P11 comes out *no primary source* for every claim.

---

## Quick start

```bash
git clone https://github.com/Gnana-Shishir-Kumar/gauss-jordan.git && cd gauss-jordan
uv sync                                   # or: python -m venv .venv && pip install -r requirements.txt && pip install -e .
cp .env.example .env                      # set NEBIUS_API_KEY (TAVILY_API_KEY only for vendor URLs and the oncology mode)
```

```bash
uv run peptide-audit                      # audit the built-in catalog -> results/peptide/atlas.html
uv run peptide-track2                     # official Track 2: submission, score vs baseline, gold review
uv run peptide-watch                      # scheduled re-audit: new papers, FAERS refresh, checks, publish or hold
uv run peptide-eval score --gate          # regression gate against evals/peptide/baseline.json
uv run streamlit run app/streamlit_app.py # web app: Peptide atlas and Oncology briefs views
uv run pytest                             # offline tests (no network, no keys)
```

The atlas is a single self-contained HTML file: open `results/peptide/atlas.html` in any browser.

---

## Peptide mode: what it does

Give it a peptide and the claims made about it, either from the built-in catalog, a vendor URL or pasted forum text. For each claim it:

1. **Finds the papers.** It searches PubMed for the peptide's names AND the claim's own outcome terms, primary studies first. Where vendors cite a parent molecule's studies, those are searched separately and marked *proxy* (TB-500 is a fragment of thymosin β4).
2. **Reads every paper.** One model call per abstract extracts a stance, species, number of subjects, dose and route, and must cite sentence numbers. A paper that only restates someone else's result, or that tests the peptide only as part of a combination, is shown but never counted.
3. **Checks every finding three times:**
   - **numbers (in code):** the subject count and dose must appear in the abstract;
   - **citations (in code):** the cited sentence numbers must exist;
   - **entailment (independent model call):** the cited sentences must actually state the finding.

   A finding that fails gets one **repair** attempt with the failure reason attached, then the same checks again.
4. **Decides the verdict in code:** *No primary source · Reviews only · Cells only · Animal only · Limited human · Supported in humans · Contradicted*. The evidence level comes from publication type, MeSH and species, so a rat study can never count as human evidence.
5. **Tests independence.** Papers are grouped into research groups by shared authors, and *leave-one-lab-out* drops the group behind most of the support and recomputes the verdict. ⚑ marks claims that get weaker without it.
6. **Pulls the safety record:** FDA approval from Drugs@FDA, FAERS report counts and top reactions, PubMed case reports, and adverse events quoted from the papers.
7. **Checks dose claims.** Animal doses are converted to a human-equivalent dose (body-surface-area scaling, FDA 2005 guidance), only to compare with the dose a claim states.

The output follows the same pattern as our Sundai *Target Atlas*: a CSV contract (`cells.csv`, `findings.csv`, `groups.csv`, `safety.csv`) and a clickable `atlas.html` where every cell opens the papers, quoted sentences and check results behind its verdict.

### Official Track 2 adapter

`peptide-track2` answers the hack's claim-to-source task in its exact format: one of `rct_supported`, `human_uncontrolled`, `animal_only`, `contradicted`, `no_evidence_found` or `not_a_factual_claim`, plus cited PMIDs and a note saying what was searched, including PubMed's count of Russian-language records. It first labels vague claims ("supports gut health") `not_a_factual_claim`, without spending a search on them. It then maps the counted findings to the official labels in code.

[integrations/peptide_evidence_hack/solution.py](integrations/peptide_evidence_hack/solution.py) is a drop-in `solution.py` for the hack repo, so the official scorer (`python -m pephack.scoring.claims`) can grade it directly.

---

## Self-checking and running on its own

The agent changes its own behaviour only through measured improvements, and it publishes only output that passes its checks.

| Piece | Command | What it guarantees |
|---|---|---|
| **Eval gate** | `peptide-eval score --gate` | Fails if the score drops more than 0.02 below the saved baseline |
| **Invariants** | `peptide-eval invariants results/peptide` | Controls behave, nothing excluded is counted, every counted finding quotes valid sentences, no human level on a non-human finding |
| **Lessons ledger** | `peptide-eval learn` | Proposes prompt lessons from failures and keeps one only if the score rises, the held-out half doesn't drop **and precision doesn't drop**. Every candidate is logged in `evals/peptide/ledger.jsonl` |
| **Repair loop** | on by default | One retry per failed finding, judged by the same independent checks (eval 0.914 → 0.952, precision unchanged) |
| **Watcher** | `peptide-watch` | Audits papers added since the last run and keeps them, refreshes FAERS/FDA, runs the checks, diffs against the published atlas, then **publishes or holds**; report in `results/peptide/watch/latest.md` |

`scripts/peptide_watch.ps1` runs the watcher weekly, with a learning round once a month. The script header has the `schtasks` command to register it; registering is left to you. Typical cost: a week with new papers takes about 30 model calls and 75 s, a week with nothing new 0 calls and about 10 s, and a full audit from scratch about 210 calls and 4–5 minutes.

The live runs have already caught real bugs, all now fixed with tests:
- FAERS counted a report twice when it matched two spellings (BPC-157: 48 reports, actually 24).
- Brand-new meta-analyses were read as human studies before PubMed had indexed them.
- NCBI rate-limit replies were silently read as "0 hits".
- The verifier was given an internal id instead of the claim text for ad-hoc claims.

---

## Deploy to the cloud

One Docker image runs everything. `docker compose` starts three services:
- **`app`:** the web UI (Peptide atlas and Oncology briefs), behind a password.
- **`watcher`:** re-audits the peptide atlas weekly and publishes only runs that pass every check.
- **`caddy`** (optional): HTTPS with an automatic certificate.

Everything the agent writes lives on a persistent volume, so redeploys keep it: the published atlas, watch reports, archived runs, the lessons ledger and the PubMed search snapshot. On each start, the image adds any new seed files to the volume and refreshes the labelled gold sets, but it never overwrites what the agent has written.

**You need:**
- **A Linux VM:** 2 vCPU, 4 GB RAM and 20–30 GB disk, CPU only. All model inference runs on Nebius Token Factory. It needs a public IP and ports 22, 80 and 443 open.
- **Docker Engine with the Compose plugin** on the VM (Compose 2.24 or newer, for optional `.env` files).
- **API keys:**
  - `NEBIUS_API_KEY` (required);
  - `NCBI_API_KEY` (free, recommended): PubMed allows 10 requests per second with it instead of 3;
  - `TAVILY_API_KEY` (optional): only needed for vendor URLs, `--discover` and the oncology mode.
- **A domain** (optional): only if you want HTTPS; otherwise use an SSH tunnel.

**Steps:**

```bash
# 1. on the VM
git clone https://github.com/Gnana-Shishir-Kumar/gauss-jordan.git && cd gauss-jordan
cp .env.example .env        # set NEBIUS_API_KEY, APP_PASSWORD (+ NCBI_API_KEY, DOMAIN, WATCH_* if wanted)

# 2. start: app + weekly watcher (add --profile https for Caddy + a certificate for $DOMAIN)
docker compose up -d --build

# 3. check it
docker compose exec app peptide-eval invariants results/peptide   # all checks should say ok
docker compose exec watcher peptide-scheduler --next              # when the next weekly run is
docker compose exec watcher peptide-scheduler --once              # run one watch now (optional)
```

Open the UI at `https://$DOMAIN`. Without a domain, open an SSH tunnel with `ssh -L 8501:localhost:8501 user@VM_IP` and use http://localhost:8501. `APP_PASSWORD` is asked for once per browser session.

| Task | Command |
|---|---|
| Latest watch report | `docker compose exec app cat results/peptide/watch/latest.md` |
| Watcher schedule and log | `docker compose logs -f watcher`, plus `results/peptide/watch/schedule.log` |
| Change the schedule | set `WATCH_DAY`, `WATCH_HOUR` (UTC), `WATCH_LEARN` (monthly / never / always) in `.env`, then `docker compose up -d` |
| Update to a new version | `git pull && docker compose up -d --build` |
| Back up everything | `docker compose cp app:/data ./gauss-backup` |

Running costs: the VM, plus model calls. A typical week takes about 30 calls, a week with no new papers 0, and the monthly learning round about 200. PubMed and openFDA are free.

## Repository layout

```
src/research_agent/
  peptide/            peptide mode: catalog, records, levels, labs, dose, extract (gates + repair), aggregate,
                      safety, audit, atlas (+ template), evaluate/lessons (eval + ledger), watch, track2, CLIs
  engine/, backends/  shared core: oncology pipeline and verifier; LLM client, PubMed/CT.gov/openFDA/Crossref, Tavily
app/streamlit_app.py  web app (Peptide atlas, Oncology briefs)
evals/peptide/        gold set, baseline, lessons ledger, eval runs
evals/official/       official hack compounds + seed gold (MIT, vendored), Track 2 outputs, gold review
results/peptide/      published atlas, CSV contract, PubMed search snapshot, watch reports
integrations/         drop-in solution.py for the official hack repo
docs/ONCOLOGY.md      oncology mode (original ODSC × Nebius README)
```

## Limits

- **Abstracts only.** Full text, figures and supplements aren't read.
- **PubMed only for literature.** No Embase and no preprints; Russian-language records are counted, but only their English abstracts are read.
- **Research groups are a heuristic** (shared authors). It's deliberately conservative: it can only make evidence look *less* independent.
- **Papers are capped per claim,** and the model's outputs are checked but can still be wrong. Every verdict links to its quotes so you can check.
- **Both gold sets need a human review pass:** our 33 labels and the hack's 12 seed labels.

## License

MIT, see [LICENSE](LICENSE). The files in `evals/official/` are from sergeicu/peptide-evidence-hack, MIT License, Copyright (c) 2026 Sundai Foundation.
