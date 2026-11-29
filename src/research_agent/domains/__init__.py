"""Domain packs: the field-specific parts of the research agent (trusted sources, source-type rules).

The engine (planning, coverage, sentence evidence, verification gates, repair) is domain-agnostic. A pack supplies
what differs per field. Packs must not import from config.py, which imports the default pack.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DomainPack:
    name: str
    description: str
    # Search allowlist grouped by the tier a domain's pages usually get (see config.py for how tiers are assigned).
    tier_domains: dict[int, tuple[str, ...]]
    tier_labels: dict[int, str]
    blocked_domains: tuple[str, ...] = ()
    # Source-type rules used by sources.classify, checked in this order.
    regulator_domains: frozenset[str] = frozenset()
    registry_domains: frozenset[str] = frozenset()
    # Domains whose abstract/supplement/meeting paths are conference abstracts rather than articles.
    abstract_path_domains: frozenset[str] = frozenset()
    # Domain -> path keywords that mark a guideline page.
    guideline_paths: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # Domains whose non-guideline pages are news (e.g. cancer.gov).
    news_unless_guideline: frozenset[str] = frozenset()
    wire_domains: frozenset[str] = frozenset()
    news_domains: frozenset[str] = frozenset()
    # Sub-areas the pack covers (e.g. oncology, peptides); informational for now.
    subdomains: tuple[str, ...] = ()

    @property
    def journal_domains(self) -> frozenset[str]:
        return frozenset(self.tier_domains.get(2, ()))

    @property
    def all_domains(self) -> list[str]:
        return [d for t in self.tier_domains.values() for d in t]


def get_pack(name: str) -> DomainPack:
    from .biotech import BIOTECH

    packs = {BIOTECH.name: BIOTECH}
    try:
        return packs[name]
    except KeyError:
        raise ValueError(f"unknown domain pack {name!r}; available: {', '.join(sorted(packs))}") from None
