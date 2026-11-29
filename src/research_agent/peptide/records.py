"""PubMed records with the metadata the audit needs in code: authors, affiliations, publication types, MeSH.

Uses Gauss's PubMedBackend for rate spacing, retries and the NCBI parameters; only the parsing is new. The abstract is
split with Gauss's deterministic sentence splitter, so sentence S3 of PMID 123 is always the same sentence.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field

from ..backends.structured import EUTILS, PubMedBackend, _pubmed_xml_date, _text
from ..retry import RateLimitedError
from ..sentences import split_sentences


@dataclass
class Record:
    pmid: str
    title: str
    journal: str = ""
    date: str = ""
    year: int | None = None
    pub_types: list[str] = field(default_factory=list)
    mesh: list[str] = field(default_factory=list)
    authors: list[str] = field(default_factory=list)  # "Sikiric P" style: last name + initials
    affiliations: list[str] = field(default_factory=list)
    sentences: list[str] = field(default_factory=list)  # title is S0, abstract sentences S1..
    doi: str = ""
    matched_via: str = "name"  # "name" | "proxy": which search terms found it

    @property
    def url(self) -> str:
        return f"https://pubmed.ncbi.nlm.nih.gov/{self.pmid}/"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Record":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def tiab(terms: tuple[str, ...] | list[str]) -> str:
    return "(" + " OR ".join(f'"{t}"[tiab]' for t in terms) + ")"


NOT_REVIEW = ' NOT (review[pt] OR "systematic review"[pt] OR editorial[pt] OR comment[pt] OR letter[pt])'


def claim_query(names: tuple[str, ...], claim_terms: tuple[str, ...], primary: bool = False) -> str:
    """Peptide names AND claim terms; `primary` excludes reviews and opinion so primary studies are not crowded out
    by the many reviews that re-cite the same animal work."""
    q = tiab(names)
    if claim_terms:
        q += " AND (" + " OR ".join(f"{t}*[tiab]" if not re.search(r"[\s/µ-]", t) else f'"{t}"[tiab]'
                                   for t in claim_terms) + ")"
    return q + NOT_REVIEW if primary else q


async def search_ids(pubmed: PubMedBackend, query: str, retmax: int) -> tuple[list[str], int]:
    """PMIDs by relevance plus the total hit count (the total is part of the evidence: zero means no literature)."""
    async def call():
        data = await pubmed.http.get_json(
            f"{EUTILS}/esearch.fcgi", pubmed._params(db="pubmed", term=query, retmode="json", retmax=retmax,
                                                      sort="relevance"), "PubMed esearch")
        # NCBI sometimes answers a rate-limited request with HTTP 200 and an error body. Read as "0 hits", that
        # would become a false "no primary source", so it is raised as a rate limit and retried.
        res = (data or {}).get("esearchresult")
        if not isinstance(res, dict) or "count" not in res or res.get("ERROR") or (data or {}).get("error"):
            raise RateLimitedError(f"PubMed esearch returned no result block: {str(data)[:120]}", 2.0)
        return res

    res = await pubmed.spaced.call(call)
    return list(res.get("idlist") or []), int(res.get("count") or 0)


async def fetch_records(pubmed: PubMedBackend, pmids: list[str], batch: int = 40) -> list[Record]:
    out: list[Record] = []
    for i in range(0, len(pmids), batch):
        ids = pmids[i:i + batch]
        xml = await pubmed.spaced.call(lambda ids=ids: pubmed.http.get_text(
            f"{EUTILS}/efetch.fcgi", pubmed._params(db="pubmed", id=",".join(ids), retmode="xml"), "PubMed efetch"))
        if xml:
            out.extend(parse_records(xml))
    return out


def parse_records(xml: str) -> list[Record]:
    root = ET.fromstring(xml)
    out = []
    for art in root.findall(".//PubmedArticle"):
        pmid = _text(art.find(".//MedlineCitation/PMID"))
        if not pmid:
            continue
        title = _text(art.find(".//ArticleTitle"))
        authors, affs = [], []
        for a in art.findall(".//AuthorList/Author"):
            last = _text(a.find("LastName"))
            if last:
                authors.append(f"{last} {_text(a.find('Initials'))}".strip())
            for af in a.findall(".//AffiliationInfo/Affiliation"):
                t = _text(af)
                if t and t not in affs:
                    affs.append(t)
        abstract = []
        for ab in art.findall(".//Abstract/AbstractText"):
            body = _text(ab)
            if body:
                label = ab.get("Label")
                abstract.append(f"{label.title()}: {body}" if label else body)
        date = _pubmed_xml_date(art) or ""
        ids = {i.get("IdType"): _text(i) for i in art.findall(".//ArticleIdList/ArticleId")}
        out.append(Record(
            pmid=pmid, title=title, journal=_text(art.find(".//Journal/Title")), date=date,
            year=int(date[:4]) if date[:4].isdigit() else None,
            pub_types=[_text(t) for t in art.findall(".//PublicationType")],
            mesh=[_text(m) for m in art.findall(".//MeshHeading/DescriptorName")],
            authors=authors, affiliations=affs[:6], doi=ids.get("doi", ""),
            sentences=[title] + split_sentences("\n".join(abstract)),
        ))
    return out
