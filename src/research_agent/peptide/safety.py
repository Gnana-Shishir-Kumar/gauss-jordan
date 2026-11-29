"""Safety record: FDA approval status (Drugs@FDA), adverse event reports (FAERS), and case reports (PubMed).

All of it is counted in code. An empty FAERS result for an unapproved research peptide means there is no surveillance
system watching it, not that it is safe; the atlas states this next to every zero.
"""

from __future__ import annotations

from ..backends.structured import OPENFDA, OpenFDABackend


async def approval(fda: OpenFDABackend, names: tuple[str, ...]) -> dict:
    for n in names:
        # Search by active ingredient: the openfda.generic_name index misses applications (for semaglutide it
        # returned only one NDA, dated 2019, and missed Ozempic's 2017 original approval).
        q = f'products.active_ingredients.name:"{n.upper()}" OR openfda.generic_name:"{n}"'
        data = await fda.spaced.call(lambda q=q: fda.http.get_json(
            f"{OPENFDA}/drugsfda.json", {"search": q, "limit": 25}, "openFDA drugsfda"))
        results = (data or {}).get("results") or []
        dates = []
        brands = set()
        for r in results:
            brands.update((r.get("openfda") or {}).get("brand_name") or [])
            brands.update(p.get("brand_name") for p in r.get("products") or [] if p.get("brand_name"))
            for s in r.get("submissions") or []:
                if s.get("submission_type") == "ORIG" and s.get("submission_status") == "AP":
                    d = s.get("submission_status_date") or ""
                    if len(d) == 8:
                        dates.append(f"{d[:4]}-{d[4:6]}-{d[6:]}")
        if results:
            return {"fda_approved": True, "first_approval": min(dates) if dates else "", "brands": sorted(brands),
                    "approval_url": f"{OPENFDA}/drugsfda.json?search={q}"}
    return {"fda_approved": False, "first_approval": "", "brands": [], "approval_url": ""}


async def faers(fda: OpenFDABackend, names: tuple[str, ...], top: int = 8) -> dict:
    """Report total and most frequent reactions across the given product names (FAERS free text and generic name)."""
    total = 0
    reactions: dict[str, int] = {}
    queries = []
    for n in names:
        q = f'patient.drug.medicinalproduct:"{n}" OR patient.drug.openfda.generic_name:"{n}"'
        queries.append(q)
        head = await fda.spaced.call(lambda q=q: fda.http.get_json(
            f"{OPENFDA}/event.json", {"search": q, "limit": 1}, "openFDA FAERS"))
        t = int((((head or {}).get("meta") or {}).get("results") or {}).get("total") or 0)
        if not t:
            continue
        total += t
        cnt = await fda.spaced.call(lambda q=q: fda.http.get_json(
            f"{OPENFDA}/event.json", {"search": q, "count": "patient.reaction.reactionmeddrapt.exact",
                                      "limit": top}, "openFDA FAERS count"))
        for r in (cnt or {}).get("results") or []:
            reactions[r["term"]] = reactions.get(r["term"], 0) + int(r["count"])
    tops = sorted(reactions.items(), key=lambda kv: -kv[1])[:top]
    return {"faers_reports": total, "faers_top_reactions": "; ".join(f"{k} ({v})" for k, v in tops),
            "faers_query": " | ".join(queries)}
