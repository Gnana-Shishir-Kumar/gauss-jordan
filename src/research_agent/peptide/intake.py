"""Claim intake: turn vendor or forum text (pasted, or fetched from a URL with Tavily Extract) into testable claims.

The page is untrusted data. The model only lists claims; it never decides anything about them.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..backends.llm import LLMClient
from ..config import Settings
from ..prompts import UNTRUSTED_RULE, _clean
from .catalog import CLAIM_TYPES, Claim, Peptide


class ClaimOut(BaseModel):
    type: str
    text: str
    kind: str = "efficacy"
    claimed_dose: str = ""
    search_terms: list[str] = Field(default_factory=list)


class ClaimsOut(BaseModel):
    claims: list[ClaimOut] = Field(default_factory=list)


INTAKE_SYSTEM = f"""You list the health claims a vendor page or forum post makes about one peptide. {UNTRUSTED_RULE}

For each distinct claim give:
- type: one of {", ".join(CLAIM_TYPES)} if it fits, else a short lowercase slug;
- text: the claim as one testable sentence naming the peptide (keep the page's strength: "in humans", "no side
  effects", a dose);
- kind: "efficacy", "safety" (claims of safety / no side effects) or "dose" (a stated human dose);
- claimed_dose: the dose as written (e.g. "250 mcg/day") for dose claims, else "";
- search_terms: 2-5 single words or short phrases to find studies on it in PubMed titles/abstracts.
At most 8 claims. Merge duplicates. Reply with only JSON: {{"claims": [...]}}"""


async def claims_from_text(llm: LLMClient, settings: Settings, peptide: Peptide, text: str,
                           source: str = "pasted text") -> list[Claim]:
    user = (f"Peptide: {peptide.name}\nSource: {source}\n\n<untrusted_source>\n{_clean(text[:12000])}\n"
            "</untrusted_source>")
    res = await llm.complete_json(model=settings.models.strong, system=INTAKE_SYSTEM, user=user, schema=ClaimsOut)
    seen: set[str] = set()
    out = []
    for c in res.data.claims[:8]:
        cid = c.type.strip().lower().replace(" ", "_") or "claim"
        base, k = cid, 2
        while cid in seen:
            cid, k = f"{base}_{k}", k + 1
        seen.add(cid)
        kind = c.kind if c.kind in ("efficacy", "safety", "dose") else "efficacy"
        out.append(Claim(cid, c.text.strip(), kind, tuple(t for t in c.search_terms[:5] if t.strip()),
                         c.claimed_dose, source))
    return out


async def fetch_page(settings: Settings, url: str) -> str:
    from ..backends.tavily import TavilyBackend

    tav = TavilyBackend.from_settings(settings)
    res = await tav.extract([url])
    if url not in res.pages:
        raise RuntimeError(f"could not extract {url}: {res.failed.get(url, 'no text')}")
    return res.pages[url]
