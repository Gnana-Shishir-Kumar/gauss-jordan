"""Biotech / healthcare pack: oncology update briefs (the original agent) and peptide claim audits.

Moved unchanged from config.py and sources.py. nccn.org is deliberately blocked: NCCN's terms prohibit automated
access, so the user supplies the guideline version.
"""

from __future__ import annotations

from . import DomainPack

BIOTECH = DomainPack(
    name="biotech",
    description="Biotech and healthcare: oncology treatment changes, peptide claims vs evidence.",
    subdomains=("oncology", "peptides"),
    tier_domains={
        1: (  # regulators, registries, guideline publishers
            "fda.gov", "ema.europa.eu", "clinicaltrials.gov", "cancer.gov", "esmo.org", "asco.org",
        ),
        2: (  # journals and PubMed / PubMed Central
            "nejm.org", "thelancet.com", "jamanetwork.com", "ascopubs.org", "annalsofoncology.org",
            "aacrjournals.org", "nature.com", "ncbi.nlm.nih.gov", "pubmed.ncbi.nlm.nih.gov",
        ),
        3: (  # conference abstract hosts
            "meetings.asco.org", "oncologypro.esmo.org", "aacr.org",
        ),
        4: (  # oncology news and company press releases (leads only)
            "ascopost.com", "onclive.com", "targetedonc.com", "cancernetwork.com",
            "prnewswire.com", "businesswire.com", "globenewswire.com",
        ),
    },
    tier_labels={
        1: "Tier 1 · regulatory / registry / guideline",
        2: "Tier 2 · peer-reviewed journal (identifier confirmed)",
        3: "Tier 3 · conference abstract (preliminary)",
        4: "Tier 4 · press release / news (lower trust)",
    },
    blocked_domains=("nccn.org",),
    regulator_domains=frozenset({"fda.gov", "ema.europa.eu"}),
    registry_domains=frozenset({"clinicaltrials.gov"}),
    abstract_path_domains=frozenset({"asco.org", "esmo.org", "ascopubs.org", "aacrjournals.org", "annalsofoncology.org"}),
    guideline_paths={"esmo.org": ("guideline",), "asco.org": ("guideline",), "cancer.gov": ("pdq", "guideline")},
    news_unless_guideline=frozenset({"cancer.gov"}),
    wire_domains=frozenset({"prnewswire.com", "businesswire.com", "globenewswire.com"}),
    news_domains=frozenset({"ascopost.com", "onclive.com", "targetedonc.com", "cancernetwork.com"}),
)
