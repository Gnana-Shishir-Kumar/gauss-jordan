"""Independent research groups, computed in code.

Two papers belong to the same group when they share a senior author (last or second-to-last), or when at least two
authors overlap and those shared authors are at least SHARED_FRACTION of the two papers' combined author list; groups
are the connected components. This is deliberately conservative: it may merge two labs that collaborated once, which
can only make evidence look *less* independent, never more.

The fraction matters for large multicentre trials. Sponsor-run outcome trials reuse a few steering-committee members
and sponsor statisticians (4 of ~30 authors), and with a bare "two shared authors" rule the components chain
separate trials (SUSTAIN-6, SELECT, SOUL) into one "lab". A small lab's papers share most of their authors, so they
still merge.

The senior-author rule is skipped between two large trials (randomized or multicentre, LARGE_TRIAL_AUTHORS or more
authors). Their last authors are the programme's clinical leads, who sign many separate trials (one lead links STEP 1
to SELECT, another STEP UP to SUSTAIN-6). For trials, independence means a different trial, not a different sponsor:
two papers from the same trial still share most of their authors and merge through the overlap rule.
"""

from __future__ import annotations

from collections import Counter

from .records import Record

SHARED_FRACTION = 0.2
LARGE_TRIAL_AUTHORS = 10
_TRIAL_TYPES = ("Randomized Controlled Trial", "Multicenter Study")


def _large_trial(rec: Record) -> bool:
    return len(rec.authors) >= LARGE_TRIAL_AUTHORS and any(t in _TRIAL_TYPES for t in rec.pub_types)


def _norm(a: str) -> str:
    parts = a.split()
    return (parts[0] + " " + parts[1][:1]).lower() if len(parts) > 1 else a.lower()


def _seniors(rec: Record) -> set[str]:
    a = [_norm(x) for x in rec.authors]
    return set(a[-2:]) if len(a) >= 2 else set(a)


def cluster(records: list[Record]) -> dict[str, str]:
    """PMID -> group id ("G1", "G2", ... by size). Records with no authors get their own group."""
    parent: dict[str, str] = {r.pmid: r.pmid for r in records}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    authors = {r.pmid: {_norm(x) for x in r.authors} for r in records}
    seniors = {r.pmid: _seniors(r) for r in records}
    large = {r.pmid: _large_trial(r) for r in records}
    ids = [r.pmid for r in records]
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            shared = authors[a] & authors[b]
            overlap = len(shared) >= 2 and len(shared) >= SHARED_FRACTION * len(authors[a] | authors[b])
            senior = ((seniors[a] & authors[b]) or (seniors[b] & authors[a])) and not (large[a] and large[b])
            if senior or overlap:
                union(a, b)
    comps: dict[str, list[str]] = {}
    for p in ids:
        comps.setdefault(find(p), []).append(p)
    ordered = sorted(comps.values(), key=lambda m: (-len(m), m[0]))
    return {p: f"G{i}" for i, members in enumerate(ordered, 1) for p in members}


def group_labels(records: list[Record], groups: dict[str, str]) -> dict[str, dict]:
    """Group id -> label (its most frequent senior author), size, and a representative affiliation."""
    by: dict[str, list[Record]] = {}
    for r in records:
        by.setdefault(groups[r.pmid], []).append(r)
    out = {}
    for g, recs in by.items():
        c = Counter(a for r in recs for a in (r.authors[-1:] if r.authors else []))
        c.update(a for r in recs for a in r.authors[:1])
        lead = c.most_common(1)[0][0] if c else "unknown authors"
        aff = next((r.affiliations[0] for r in recs if r.affiliations), "")
        out[g] = {"group": g, "label": f"{lead} et al.", "n_papers": len(recs), "affiliation": aff[:160],
                  "pmids": [r.pmid for r in recs]}
    return out
