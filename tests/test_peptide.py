"""Peptide audit, offline: fake PubMed / openFDA HTTP and a fake model, real parsing, gates, verdicts and atlas."""

from __future__ import annotations

import asyncio
import csv
import json
import re

import pytest

from research_agent.backends.llm import LLMResult
from research_agent.backends.structured import OpenFDABackend, PubMedBackend
from research_agent.config import Settings
from research_agent.peptide import aggregate, atlas, dose, labs, levels
from research_agent.peptide.audit import run_audit
from research_agent.peptide.catalog import Claim, Peptide, load_catalog
from research_agent.peptide.extract import Finding, PaperFindings, Verdict, code_gates
from research_agent.peptide.records import Record, parse_records

PAPERS = {
    "1001": dict(title="BPC 157 and Achilles tendon healing in rats.",
                 abstract=["BPC 157 improved Achilles tendon healing in rats.",
                           "Forty rats received 10 µg/kg intraperitoneally once daily for 14 days."],
                 types=["Journal Article"], mesh=["Animals", "Rats", "Tendons"],
                 authors=[("Krivic", "A"), ("Seiwerth", "S"), ("Sikiric", "P")]),
    "1002": dict(title="Pentadecapeptide BPC 157 heals colitis in rats.",
                 abstract=["BPC 157 healed colitis lesions in rats.", "Rats received 10 ng/kg orally."],
                 types=["Journal Article"], mesh=["Animals", "Rats", "Colitis"],
                 authors=[("Vuksic", "T"), ("Seiwerth", "S"), ("Sikiric", "P")]),
    "1003": dict(title="BPC 157: a review.", abstract=["BPC 157 is said to heal tendons."],
                 types=["Journal Article", "Review"], mesh=["Humans"], authors=[("Other", "Q")]),
    "2001": dict(title="Once-weekly semaglutide in adults with obesity.",
                 abstract=["Semaglutide reduced body weight by 14.9% in 1961 adults with obesity.",
                           "Nausea was the most common adverse event."],
                 types=["Journal Article", "Randomized Controlled Trial"], mesh=["Humans", "Obesity"],
                 authors=[("Wilding", "JPH"), ("Kushner", "RF")]),
    "2002": dict(title="Semaglutide and weight in adults with type 2 diabetes.",
                 abstract=["Semaglutide lowered body weight versus placebo in 1210 adults.",
                           "Gastrointestinal adverse events were more frequent with semaglutide."],
                 types=["Journal Article", "Randomized Controlled Trial"], mesh=["Humans"],
                 authors=[("Davies", "M"), ("Lingvay", "I")]),
}
IDS = {"BPC": ["1001", "1002", "1003"], "semaglutide": ["2001", "2002"]}


def article_xml(pmid: str, p: dict) -> str:
    authors = "".join(f"<Author><LastName>{a}</LastName><Initials>{i}</Initials>"
                      f"<AffiliationInfo><Affiliation>Lab of {a}</Affiliation></AffiliationInfo></Author>"
                      for a, i in p["authors"])
    return (f"<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article><Journal><Title>J Test</Title>"
            f"<JournalIssue><PubDate><Year>2020</Year><Month>Mar</Month></PubDate></JournalIssue></Journal>"
            f"<ArticleTitle>{p['title']}</ArticleTitle><Abstract>"
            + "".join(f"<AbstractText>{s}</AbstractText>" for s in p["abstract"])
            + f"</Abstract><AuthorList>{authors}</AuthorList><PublicationTypeList>"
            + "".join(f"<PublicationType>{t}</PublicationType>" for t in p["types"])
            + "</PublicationTypeList></Article><MeshHeadingList>"
            + "".join(f"<MeshHeading><DescriptorName>{m}</DescriptorName></MeshHeading>" for m in p["mesh"])
            + "</MeshHeadingList></MedlineCitation><PubmedData><ArticleIdList>"
            f"<ArticleId IdType=\"pubmed\">{pmid}</ArticleId></ArticleIdList></PubmedData></PubmedArticle>")


class FakeHTTP:
    def __init__(self):
        self.calls = []

    async def get_json(self, url, params=None, label=""):
        self.calls.append((url, params))
        params = params or {}
        if "esearch" in url:
            term = params["term"]
            if '"case reports"[pt]' in term:
                return {"esearchresult": {"idlist": [], "count": "1" if "BPC" in term else "0"}}
            ids = next((v for k, v in IDS.items() if k in term), [])
            return {"esearchresult": {"idlist": ids[: int(params.get("retmax", 20))], "count": str(len(ids))}}
        if url.endswith("drugsfda.json"):
            if "semaglutide" not in params["search"]:
                return None
            return {"results": [{"openfda": {"brand_name": ["OZEMPIC"]}, "submissions": [
                {"submission_type": "ORIG", "submission_status": "AP", "submission_status_date": "20171205"}]}]}
        if url.endswith("event.json"):
            if "semaglutide" not in params["search"]:
                return None
            if "count" in params:
                return {"results": [{"term": "NAUSEA", "count": 50}, {"term": "VOMITING", "count": 20}]}
            return {"meta": {"results": {"total": 100}}}
        raise AssertionError(url)

    async def get_text(self, url, params=None, label=""):
        ids = params["id"].split(",")
        return "<PubmedArticleSet>" + "".join(article_xml(i, PAPERS[i]) for i in ids) + "</PubmedArticleSet>"


def _f(claim, stance, species, ids, n=None, dose_="", summary=""):
    return Finding(claim_id=claim, stance=stance, species=species, subjects_n=n, dose=dose_, sentence_ids=ids,
                   summary=summary)


FINDINGS = {
    "1001": [_f("tendon", "supports", "rats", [1, 2], n=None, dose_="10 µg/kg"),
             _f("dose", "supports", "rat", [2], dose_="10 µg/kg"),
             _f("safety", "supports", "rats", [9])],  # sentence 9 does not exist -> gate 2 fails
    "1002": [_f("gut", "supports", "rats", [1, 2], dose_="99 ng/kg")],  # 99 not in text -> gate 1 blanks dose
    "1003": [_f("tendon", "supports", "unknown", [1], summary="review")],
    "2001": [_f("weight", "supports", "adults", [1], n=1961), _f("safety", "contradicts", "adults", [2])],
    "2002": [_f("weight", "supports", "adults", [1], n=1210), _f("safety", "contradicts", "adults", [2])],
}


class FakeLLM:
    def __init__(self):
        self.calls = 0

    async def complete_json(self, *, model, system, user, schema, context=None):
        self.calls += 1
        if schema is PaperFindings:
            pmid = re.search(r'pmid="(\d+)"', user).group(1)
            return LLMResult(data=PaperFindings(findings=FINDINGS.get(pmid, [])), model=model)
        if schema is Verdict:
            return LLMResult(data=Verdict(verdict="supported", note="ok"), model=model)
        raise AssertionError(schema)


def _backends():
    http = FakeHTTP()
    pm = PubMedBackend(http)
    pm.spaced.interval = 0
    fda = OpenFDABackend(http)
    fda.spaced.interval = 0
    return pm, fda


def _catalog():
    return [p for p in load_catalog() if p.id in ("bpc-157", "semaglutide", "zx-p11")]


@pytest.fixture
def audited(tmp_path):
    pm, fda = _backends()
    llm = FakeLLM()
    run = asyncio.run(run_audit(_catalog(), llm=llm, settings=Settings(), out_dir=tmp_path, pubmed=pm, fda=fda,
                                log=lambda *_: None))
    cells = {(r["peptide"], r["claim_id"]): r for r in csv.DictReader((tmp_path / "cells.csv").open(encoding="utf-8"))}
    return tmp_path, run, cells, llm


def test_parse_records_reads_metadata():
    r = parse_records("<PubmedArticleSet>" + article_xml("2001", PAPERS["2001"]) + "</PubmedArticleSet>")[0]
    assert r.pmid == "2001" and r.year == 2020 and "Randomized Controlled Trial" in r.pub_types
    assert r.authors == ["Wilding JPH", "Kushner RF"] and r.sentences[0].startswith("Once-weekly")
    assert levels.record_level(r) == "human_rct"


def test_levels_bound_by_species():
    rec = Record(pmid="1", title="t", pub_types=["Randomized Controlled Trial"], mesh=["Animals", "Rats"])
    assert levels.finding_level(rec, "rats") == "animal"
    assert levels.finding_level(rec, "patients") == "human_rct"
    rev = Record(pmid="2", title="t", pub_types=["Journal Article", "Review"])
    assert levels.finding_level(rev, "humans") == "review"


def test_labs_cluster_by_senior_author():
    recs = [Record(pmid=p, title="", authors=[f"{a} {i}" for a, i in PAPERS[p]["authors"]]) for p in PAPERS]
    g = labs.cluster(recs)
    assert g["1001"] == g["1002"] == "G1"
    assert len({g["1003"], g["2001"], g["2002"]}) == 3


def test_hed_conversion():
    assert dose.hed_total_mcg("10 µg/kg", "rat") == pytest.approx(10 * 6 / 37 * 70, rel=1e-3)
    assert dose.hed_total_mcg("10 ng/kg", "mouse") == pytest.approx(0.01 * 3 / 37 * 70, rel=1e-3)
    assert dose.claimed_mcg("250 mcg/day") == 250
    assert dose.hed_total_mcg("10 µg/kg", "zebrafish") is None


def test_code_gates_blank_unsupported_numbers_and_reject_bad_ids():
    rec = Record(pmid="1", title="T", sentences=["T", "Rats received 10 ng/kg orally."])
    g = code_gates(_f("gut", "supports", "rat", [1], n=40, dose_="99 ng/kg"), rec)
    assert g["numbers"] == "fail" and g["dose"] == "" and g["subjects_n"] is None and g["ids"] == "pass"
    g = code_gates(_f("gut", "supports", "rat", [5]), rec)
    assert g["ids"] == "fail"


def test_numbers_in_thousands_words_and_decimal_comma():
    assert "18918" in dose.numbers_in("18,918 adults") and "18.918" not in dose.numbers_in("18,918 adults")
    assert dose.number_present(18918, "We enrolled 18,918 adults.")
    assert dose.number_present(24, "Twenty-four male Wistar rats were randomized.")
    assert dose.number_present(8, "four groups, with eight rats in each group")
    assert dose.number_present(12, "Twelve women received one dose.")
    assert dose.numbers_in("0,5 mg") == {"0.5"} and dose.numbers_in("2.40 mg") == {"2.4"}
    assert not dose.number_present(25, "Twenty rats and five mice")  # 20 and 5, not 25


def test_code_gates_find_numbers_in_uncited_sentences():
    rec = Record(pmid="1", title="T", sentences=[
        "T", "Thirty-two rats were assigned to four groups.", "Rats received 10 µg/kg BPC 157 daily.",
        "Tendon load to failure improved."])
    g = code_gates(_f("tendon", "supports", "rat", [3], n=32, dose_="10 µg/kg"), rec)
    assert g["numbers"] == "pass" and g["subjects_n"] == 32 and g["dose"] == "10 µg/kg"
    assert g["valid_ids"] == [1, 2, 3] and "[S1]" in g["quote"] and "[S2]" in g["quote"]
    assert "S1" in g["numbers_note"] and "S2" in g["numbers_note"]
    g = code_gates(_f("tendon", "supports", "rat", [1, 2, 3], n=32, dose_="10 µg/kg"), rec)
    assert g["numbers"] == "pass" and g["numbers_note"] == "" and g["valid_ids"] == [1, 2, 3]
    g = code_gates(_f("tendon", "supports", "rat", [3], n=40), rec)
    assert g["numbers"] == "fail" and g["subjects_n"] is None and g["valid_ids"] == [3]


def test_labs_do_not_chain_large_trials_through_a_few_shared_authors():
    committee = ["Deanfield J", "Hovingh G", "Emerson S", "Brownfrandsen K"]
    def trial(pmid, tag):
        return Record(pmid=pmid, title="", authors=[f"Author{tag}{i} X" for i in range(14)] + committee
                      + [f"Senior{tag} A", f"Last{tag} B"])
    recs = [trial("1", "A"), trial("2", "B"), trial("3", "C")]
    g = labs.cluster(recs)
    assert len(set(g.values())) == 3
    # a small lab: papers sharing most of their authors still merge, even with a different last author
    lab = [Record(pmid="4", title="", authors=["Smith J", "Doe A", "Roe B", "Lee C"]),
           Record(pmid="5", title="", authors=["Doe A", "Roe B", "Kim D", "Park E"])]
    g = labs.cluster(lab)
    assert g["4"] == g["5"]


def test_labs_large_trials_not_linked_by_a_shared_clinical_lead():
    rct = ["Randomized Controlled Trial", "Multicenter Study"]
    def paper(pmid, tag, last, extra=(), types=rct, n=14):
        return Record(pmid=pmid, title="", pub_types=list(types),
                      authors=[f"Author{tag}{i} X" for i in range(n)] + list(extra) + [last])
    # trial A's last author is a co-author on trial B: separate trials, not one lab
    a, b = paper("1", "A", "Lead K"), paper("2", "B", "Other L", extra=["Lead K"])
    g = labs.cluster([a, b])
    assert g["1"] != g["2"]
    # the same link between small lab papers (or non-trials) still merges them
    a, b = paper("3", "A", "Lead K", n=4), paper("4", "B", "Other L", extra=["Lead K"], n=4)
    assert len(set(labs.cluster([a, b]).values())) == 1
    a, b = paper("5", "A", "Lead K", types=["Journal Article"]), paper("6", "B", "Other L", extra=["Lead K"])
    assert len(set(labs.cluster([a, b]).values())) == 1
    # two papers from the same trial share most authors and merge through the overlap rule
    main = paper("7", "A", "Lead K")
    follow = Record(pmid="8", title="", pub_types=rct, authors=main.authors[2:] + ["New M"])
    assert len(set(labs.cluster([main, follow]).values())) == 1


def test_verdicts_and_leave_one_lab_out(audited):
    _, run, cells, _ = audited
    tendon = cells[("bpc-157", "tendon")]
    assert tendon["verdict"] == "animal_only"
    assert tendon["n_groups_supporting"] == "1" and tendon["n_reviews"] == "1"  # the review never counts as support
    assert tendon["survives_leave_one_lab_out"] == "False"
    gut = cells[("bpc-157", "gut")]
    assert gut["verdict"] == "animal_only" and gut["survives_leave_one_lab_out"] == "False"
    assert gut["verdict_without_top_group"] == "no_primary_source"
    assert cells[("bpc-157", "safety")]["verdict"] == "no_primary_source"  # its only finding cited a bad id
    assert "not evidence of safety" in cells[("bpc-157", "safety")]["note"]
    assert cells[("semaglutide", "weight")]["verdict"] == "supported_human"
    assert cells[("semaglutide", "weight")]["human_subjects_supporting"] == str(1961 + 1210)
    assert cells[("semaglutide", "safety")]["verdict"] == "contradicted"
    assert all(cells[("zx-p11", c)]["verdict"] == "no_primary_source" for c in ("tendon", "safety"))
    assert not run["errors"]


def test_dose_claim_compared_with_animal_hed(audited):
    _, _, cells, _ = audited
    d = cells[("bpc-157", "dose")]
    assert float(d["claimed_dose_mcg"]) == 250
    assert float(d["animal_hed_mcg_min"]) == pytest.approx(113.5, abs=0.1)


def test_safety_record(audited):
    out, _, _, _ = audited
    s = {r["peptide"]: r for r in csv.DictReader((out / "safety.csv").open(encoding="utf-8"))}
    assert s["semaglutide"]["fda_approved"] == "True" and s["semaglutide"]["first_approval"] == "2017-12-05"
    assert s["semaglutide"]["faers_reports"] == "100" and "NAUSEA (50)" in s["semaglutide"]["faers_top_reactions"]
    assert s["bpc-157"]["fda_approved"] == "False" and "no surveillance" in s["bpc-157"]["faers_note"]
    assert s["bpc-157"]["pubmed_case_reports"] == "1"


def test_rerun_uses_cache(audited):
    out, _, _, llm = audited
    pm, fda = _backends()
    llm2 = FakeLLM()
    asyncio.run(run_audit(_catalog(), llm=llm2, settings=Settings(), out_dir=out, pubmed=pm, fda=fda,
                          log=lambda *_: None))
    assert llm.calls > 0 and llm2.calls == 0
    assert not any("efetch" in u for u, _ in pm.http.calls)
    # PubMed relevance ranking is not deterministic: the rerun reuses the search snapshot instead of re-querying
    assert not any("esearch" in u for u, _ in pm.http.calls)
    run = json.loads((out / "run.json").read_text(encoding="utf-8"))
    assert run["searches_fresh"] == 0 and run["searches_cached"] > 0 and run["search_snapshot"]


def test_refresh_search_queries_pubmed_again(audited):
    out, _, _, _ = audited
    pm, fda = _backends()
    asyncio.run(run_audit(_catalog(), llm=FakeLLM(), settings=Settings(), out_dir=out, pubmed=pm, fda=fda,
                          log=lambda *_: None, refresh_search=True))
    assert any("esearch" in u for u, _ in pm.http.calls)


def test_atlas_builds_self_contained(audited):
    out, _, _, _ = audited
    path = atlas.build(out)
    html = path.read_text(encoding="utf-8")
    assert "__ATLAS_JSON__" not in html and "http" not in html.split("<script")[0].replace("https://pubmed", "")
    blob = re.search(r'<script id="atlas-data" type="application/json">(.*?)</script>', html, re.S).group(1)
    data = json.loads(blob)
    assert {p["id"] for p in data["peptides"]} == {"bpc-157", "semaglutide", "zx-p11"}
    assert any(f["pmid"] == "1001" for f in data["findings"])


def test_atlas_rejects_bad_contract(tmp_path):
    (tmp_path / "cells.csv").write_text("peptide,claim\nx,y\n", encoding="utf-8")
    with pytest.raises(ValueError, match="claim_id"):
        atlas.build(tmp_path)


def test_background_and_combination_findings_never_count(tmp_path):
    pm, fda = _backends()
    llm = FakeLLM()
    saved = FINDINGS["1002"]
    FINDINGS["1002"] = [Finding(claim_id="gut", stance="supports", species="human", sentence_ids=[1],
                                basis="background"),
                        Finding(claim_id="muscle", stance="supports", species="rats", sentence_ids=[1],
                                peptide_alone=False)]
    try:
        asyncio.run(run_audit([p for p in _catalog() if p.id == "bpc-157"], llm=llm, settings=Settings(),
                              out_dir=tmp_path, pubmed=pm, fda=fda, log=lambda *_: None))
    finally:
        FINDINGS["1002"] = saved
    rows = {r["claim_id"]: r for r in csv.DictReader((tmp_path / "findings.csv").open(encoding="utf-8"))
            if r["pmid"] == "1002"}
    assert rows["gut"]["counts"] == "False" and "background" in rows["gut"]["excluded"]
    assert rows["gut"]["level"] == "review"  # a human statement inside a rat paper
    assert rows["muscle"]["counts"] == "False" and "combination" in rows["muscle"]["excluded"]
    cells = {r["claim_id"]: r for r in csv.DictReader((tmp_path / "cells.csv").open(encoding="utf-8"))}
    assert cells["gut"]["verdict"] == "no_primary_source" and cells["muscle"]["verdict"] == "no_primary_source"


def test_reviews_never_decide_a_verdict():
    row = dict(counts=True, level="review", stance="contradicts", group="G1", species="human", subjects_n=None,
               matched_via="name", dose="")
    assert aggregate.verdict([row])[0] == "review_only"
    assert aggregate.verdict([row, {**row, "level": "animal", "stance": "supports"}])[0] == "animal_only"


def test_custom_peptide_aggregate_without_findings():
    p = Peptide("x", "X", terms=("X",), claims=(Claim("tendon", "X heals tendons."),))
    c = aggregate.cell(p, p.claims[0], [], {}, 0)
    assert c["verdict"] == "no_primary_source" and c["survives_leave_one_lab_out"] is True


def test_pubmed_error_body_is_retried_not_read_as_zero_hits():
    from research_agent.peptide.records import search_ids

    class Flaky(FakeHTTP):
        n = 0

        async def get_json(self, url, params=None, label=""):
            Flaky.n += 1
            if Flaky.n == 1:
                return {"error": "API rate limit exceeded"}
            return await super().get_json(url, params, label)

    pm = PubMedBackend(Flaky(), base_delay=0, max_delay=0)
    pm.spaced.interval = 0
    ids, n = asyncio.run(search_ids(pm, '("BPC-157"[tiab])', 5))
    assert n == 3 and ids == ["1001", "1002", "1003"] and Flaky.n == 2


# --- eval gate and lessons ledger -------------------------------------------------------------------------------

from research_agent.peptide import evaluate, lessons as ledger_mod  # noqa: E402
from research_agent.peptide.extract import Cache, extract_system  # noqa: E402
from research_agent.peptide.lessons import Proposed  # noqa: E402

GOLD = [
    {"peptide": "bpc-157", "pmid": "1001", "claim_id": "tendon", "evidence": True, "stance_in": ["supports"],
     "level_in": ["animal"], "why": "rat tendon"},
    {"peptide": "bpc-157", "pmid": "1003", "claim_id": "tendon", "evidence": False, "stance_in": [], "level_in": [],
     "why": "review"},
    {"peptide": "semaglutide", "pmid": "2001", "claim_id": "weight", "evidence": True, "stance_in": ["supports"],
     "level_in": ["human_rct"], "why": "RCT"},
    {"peptide": "bpc-157", "pmid": "1002", "claim_id": "gut", "evidence": True, "stance_in": ["supports"],
     "level_in": ["animal"], "why": "rat colitis"},
]


class LearningLLM(FakeLLM):
    """Gets 1002/gut wrong (calls it background) unless the prompt carries the FIX lesson; the BAD lesson breaks
    2001/weight. Proposes both lessons, so learn() has to keep one and reject the other."""

    async def complete_json(self, *, model, system, user, schema, context=None):
        if schema is Proposed:
            self.calls += 1
            return LLMResult(data=Proposed(lessons=["FIX: a result the study itself reports is own_result.",
                                                    "BAD: treat every randomized trial as background."]), model=model)
        res = await super().complete_json(model=model, system=system, user=user, schema=schema, context=context)
        if schema is PaperFindings:
            pmid = re.search(r'pmid="(\d+)"', user).group(1)
            fs = [f.model_copy() for f in res.data.findings]
            for f in fs:
                if pmid == "1002" and "FIX:" not in system:
                    f.basis = "background"
                if pmid == "2001" and "BAD:" in system:
                    f.basis = "background"
            return LLMResult(data=PaperFindings(findings=fs), model=model)
        return res


def test_eval_scores_against_gold(tmp_path):
    pm, _ = _backends()
    res = asyncio.run(evaluate.score((), llm=FakeLLM(), settings=Settings(), cache=Cache(tmp_path), pubmed=pm,
                                     gold=GOLD))
    s = res["summary"]
    assert s["score"] == 1.0 and s["items_correct"] == 4 and s["evidence_precision"] == 1.0
    assert {i["split"] for i in res["items"]} <= {"train", "test"}


def test_learn_accepts_only_lessons_that_improve_the_eval(tmp_path, monkeypatch):
    pm, _ = _backends()
    monkeypatch.setattr(evaluate, "split_of", lambda pmid: "train" if pmid == "1002" else "test")
    llm = LearningLLM()
    res = asyncio.run(evaluate.learn(llm=llm, settings=Settings(), cache=Cache(tmp_path / "c"), pubmed=pm,
                                     gold=GOLD, root=tmp_path, log=lambda *_: None))
    assert res["baseline"]["score"] < 1.0 and res["final"]["score"] == 1.0
    assert [x.split(":")[0] for x in res["accepted"]] == ["FIX"]
    assert [x.split(":")[0] for x in res["rejected"]] == ["BAD"]
    assert ledger_mod.accepted_lessons(tmp_path) == ("FIX: a result the study itself reports is own_result.",)
    hist = ledger_mod.history(tmp_path)
    assert [h["decision"] for h in hist] == ["accepted", "rejected"]
    assert hist[1]["after"]["test"] < hist[1]["before"]["test"]


def test_lessons_change_prompt_and_cache_key(tmp_path):
    assert extract_system() != extract_system(("Always check X.",))
    assert "Always check X." in extract_system(("Always check X.",))
    pm, fda = _backends()
    llm = FakeLLM()
    kw = dict(settings=Settings(), out_dir=tmp_path, pubmed=pm, fda=fda, log=lambda *_: None)
    pep = [p for p in _catalog() if p.id == "semaglutide"]
    asyncio.run(run_audit(pep, llm=llm, lessons=(), **kw))
    n = llm.calls
    asyncio.run(run_audit(pep, llm=llm, lessons=(), **kw))
    assert llm.calls == n  # cached
    run = asyncio.run(run_audit(pep, llm=llm, lessons=("Always check X.",), **kw))
    assert llm.calls > n and run["lessons"] == ["Always check X."]


def test_proposed_lessons_are_filtered():
    class P(FakeLLM):
        async def complete_json(self, *, model, system, user, schema, context=None):
            return LLMResult(data=Proposed(lessons=["Mention PMID 12345678 here.", "short", "Keep this general rule.",
                                                    "Keep this general rule."]), model=model)

    out = asyncio.run(ledger_mod.propose(P(), Settings(), [GOLD[0] | {"got_evidence": False, "got_stance": "x",
                                                                       "got_level": "y"}], ()))
    assert out == ["Keep this general rule."]


def test_invariants(audited):
    out, _, _, _ = audited
    checks = evaluate.invariants(out)
    assert checks and all(c["ok"] for c in checks), checks
    rows = list(csv.DictReader((out / "findings.csv").open(encoding="utf-8")))
    rows[0]["counts"], rows[0]["excluded"] = "True", "peptide tested only in a combination"
    with (out / "findings.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    assert not all(c["ok"] for c in evaluate.invariants(out))


def test_accept_rejects_a_precision_drop():
    before = {"score": 0.914, "test": 0.879, "evidence_precision": 1.0}
    assert not evaluate.accept(before, {"score": 0.933, "test": 0.914, "evidence_precision": 0.944})
    assert evaluate.accept(before, {"score": 0.933, "test": 0.914, "evidence_precision": 1.0})
    assert not evaluate.accept(before, {"score": 0.95, "test": 0.85, "evidence_precision": 1.0})


class RepairLLM(FakeLLM):
    """1001/safety first cites a sentence that does not exist; on repair it cites S2 (fixed). 1002/gut is judged
    'partial' by the verifier; on repair the model withdraws it."""

    async def complete_json(self, *, model, system, user, schema, context=None):
        if schema is PaperFindings and "failed an independent check" in user:
            self.calls += 1
            pmid = re.search(r'pmid="(\d+)"', user).group(1)
            fixed = {"1001": [_f("safety", "supports", "rats", [2])],
                     "1002": [_f("gut", "not_addressed", "", [])]}.get(pmid, [])
            return LLMResult(data=PaperFindings(findings=fixed), model=model)
        if schema is Verdict and 'pmid="1002"' in user:
            self.calls += 1
            return LLMResult(data=Verdict(verdict="partial", note="different outcome"), model=model)
        return await super().complete_json(model=model, system=system, user=user, schema=schema, context=context)


def _bpc_rows(tmp_path, repair):
    pm, fda = _backends()
    asyncio.run(run_audit([p for p in _catalog() if p.id == "bpc-157"], llm=RepairLLM(), settings=Settings(),
                          out_dir=tmp_path, pubmed=pm, fda=fda, log=lambda *_: None, lessons=(), repair=repair))
    return {(r["pmid"], r["claim_id"]): r for r in csv.DictReader((tmp_path / "findings.csv").open(encoding="utf-8"))}


def test_repair_fixes_a_bad_citation_and_allows_withdrawal(tmp_path):
    off = _bpc_rows(tmp_path / "off", repair=False)
    assert off[("1001", "safety")]["counts"] == "False" and off[("1001", "safety")]["repair"] == ""
    on = _bpc_rows(tmp_path / "on", repair=True)
    fixed = on[("1001", "safety")]
    assert fixed["counts"] == "True" and fixed["repair"] == "repaired" and fixed["sentence_ids"].startswith("S2")
    gut = on[("1002", "gut")]
    assert gut["counts"] == "False" and gut["repair"].startswith("withdrawn")
    assert on[("1001", "tendon")]["repair"] == ""  # passing findings are untouched


# --- watcher -----------------------------------------------------------------------------------------------------

from research_agent.peptide import watch as watch_mod  # noqa: E402


class GrowingHTTP(FakeHTTP):
    """A second PubMed 'week': a new BPC-157 human trial (1004) appears only in date-windowed searches, and FAERS
    grows from 0 to 12 reports for BPC-157."""

    async def get_json(self, url, params=None, label=""):
        params = params or {}
        if "esearch" in url and "[edat]" in params.get("term", "") and "BPC" in params["term"]:
            return {"esearchresult": {"idlist": ["1004"], "count": "1"}}
        if url.endswith("event.json") and "BPC" in params.get("search", ""):
            if "count" in params:
                return {"results": [{"term": "INJECTION SITE PAIN", "count": 12}]}
            return {"meta": {"results": {"total": 12}}}
        return await super().get_json(url, params, label)


PAPERS["1004"] = dict(title="BPC-157 for tendinopathy: a randomized controlled trial.",
                      abstract=["BPC-157 improved tendon healing versus placebo in 60 patients."],
                      types=["Journal Article", "Randomized Controlled Trial"], mesh=["Humans"],
                      authors=[("Novak", "J"), ("Horvat", "M")])
FINDINGS["1004"] = [_f("tendon", "supports", "patients", [1], n=60)]


def _watch(tmp_path, http, **kw):
    pm = PubMedBackend(http)
    pm.spaced.interval = 0
    fda = OpenFDABackend(http)
    fda.spaced.interval = 0
    return asyncio.run(watch_mod.watch([p for p in _catalog() if p.id in ("bpc-157", "zx-p11")], llm=FakeLLM(),
                                       settings=Settings(), out_dir=tmp_path, pubmed=pm, fda=fda, gate=False,
                                       log=lambda *_: None, **kw))


def test_watch_publishes_and_reports_changes(tmp_path):
    first = _watch(tmp_path, FakeHTTP())
    assert first["status"] == "published" and (tmp_path / "atlas.html").is_file()
    second = _watch(tmp_path, GrowingHTTP(), since="2026/11/25")
    d = second["diff"]
    assert second["status"] == "published"
    assert {(n["pmid"]) for n in d["new_papers"]} == {"1004"}
    assert any(e["pmid"] == "1004" and e["claim_id"] == "tendon" for e in d["new_evidence"])
    assert any(v["claim_id"] == "tendon" and v["from"] == "animal_only" and v["to"] == "limited_human"
               and v["direction"] == "stronger" for v in d["verdicts"])
    faers = next(s for s in d["safety"] if s["what"] == "FAERS reports")
    assert (faers["from"], faers["to"], faers["signal"]) == (0, 12, True)
    md = (tmp_path / "watch" / "latest.md").read_text(encoding="utf-8")
    assert "Status: published" in md and "PMID 1004" in md and "⚠ bpc-157: FAERS reports 0 → 12" in md
    assert len(list((tmp_path / "history").iterdir())) == 1  # first run archived


def test_watch_holds_when_a_check_fails(tmp_path, monkeypatch):
    _watch(tmp_path, FakeHTTP())
    before = (tmp_path / "cells.csv").read_text(encoding="utf-8")
    monkeypatch.setattr(watch_mod.evaluate, "invariants",
                        lambda d: [{"check": "negative control has no primary source", "ok": False, "detail": "x"}])
    rep = _watch(tmp_path, GrowingHTTP(), since="2026/11/25")
    assert rep["status"] == "held" and "negative control" in rep["status_reason"]
    assert (tmp_path / "cells.csv").read_text(encoding="utf-8") == before  # published output untouched
    assert "Status: held" in (tmp_path / "watch" / "latest.md").read_text(encoding="utf-8")


def test_no_change_week(tmp_path):
    _watch(tmp_path, FakeHTTP())
    rep = _watch(tmp_path, FakeHTTP(), since="2026/11/25")
    assert rep["status"] == "published" and not rep["diff"]["changed"]
    assert "No verdict, evidence or safety change." in (tmp_path / "watch" / "latest.md").read_text(encoding="utf-8")


def test_watch_keeps_new_papers_after_their_window(tmp_path):
    _watch(tmp_path, FakeHTTP())
    _watch(tmp_path, GrowingHTTP(), since="2026/11/25")
    third = _watch(tmp_path, FakeHTTP(), since="2026/12/02")  # 1004 no longer in any date window
    rows = list(csv.DictReader((tmp_path / "findings.csv").open(encoding="utf-8")))
    assert any(r["pmid"] == "1004" and r["counts"] == "True" for r in rows)
    assert third["diff"]["verdicts"] == []  # the human trial's verdict holds; nothing vanished


def test_fresh_review_detected_from_title():
    rec = Record(pmid="9", title="Atrial fibrillation with semaglutide: a systematic review and meta-analysis.",
                 pub_types=["Journal Article"])
    assert levels.finding_level(rec, "humans") == "review"
    rct = Record(pmid="8", title="A randomized trial, with a review of prior work.",
                 pub_types=["Randomized Controlled Trial"])
    assert levels.record_level(rct) == "human_rct"


# --- official Track 2 adapter ------------------------------------------------------------------------------------

from research_agent.peptide import track2  # noqa: E402


def _fx(stance, level, counts=True, pmid="1"):
    return {"pmid": pmid, "stance": stance, "level": level, "counts": counts, "species": "x"}


def test_track2_mapping():
    m = lambda fs, k="efficacy": track2.map_verdict(fs, k)[0]  # noqa: E731
    assert m([]) == "no_evidence_found"
    assert m([_fx("supports", "review")]) == "no_evidence_found"  # reviews never count
    assert m([_fx("supports", "human_rct")]) == "rct_supported"
    assert m([_fx("supports", "human_case")]) == "human_uncontrolled"
    assert m([_fx("supports", "animal")]) == "animal_only"
    assert m([_fx("no_effect", "human_rct")]) == "contradicted"  # AOD-9604 pattern
    assert m([_fx("supports", "human_rct", pmid="1"), _fx("no_effect", "human_trial", pmid="2")]) == "rct_supported"
    assert m([_fx("supports", "human_rct", counts=False), _fx("supports", "animal")]) == "animal_only"
    v, basis, _ = track2.map_verdict([_fx("supports", "human_case", pmid="9"), _fx("supports", "animal")], "harm")
    assert v == "human_uncontrolled" and [b["pmid"] for b in basis] == ["9"]


def test_track2_compounds_and_scoring():
    comps = track2.official_compounds()
    assert len(comps) == 24 and comps["aod-9604"]["status_hypothesis"] == "failed"
    aod = track2.peptide_for("AOD-9604", comps)
    assert aod.terms == ("AOD-9604", "AOD9604", "AOD 9604", "hGH fragment 176-191") and aod.fda_names == ("AOD-9604",)
    tb = track2.peptide_for("TB-500", comps)
    assert "thymosin beta-4" not in [t.lower() for t in tb.terms] and tb.proxy_terms  # ours keeps the proxy apart
    gold = track2.load_jsonl(track2.OFFICIAL / "claims.jsonl")
    perfect = [{"id": g["id"], "verdict": g["verdict"], "cited_ids": []} for g in gold]
    s = track2.score(gold, perfect)
    assert s["accuracy"] == 1.0 and s["macro_f1"] == 1.0 and s["control_accuracy"] == 1.0
    const = [{"id": g["id"], "verdict": "rct_supported", "cited_ids": []} for g in gold]
    assert track2.score(gold, const)["macro_f1"] <= s["majority_baseline"]["macro_f1"] + 1e-9


def test_track2_not_factual_short_circuits(tmp_path):
    class SpecLLM(FakeLLM):
        async def complete_json(self, *, model, system, user, schema, context=None):
            self.calls += 1
            return LLMResult(data=track2.ClaimSpec(factual=False, reason="names no outcome"), model=model)

    llm = SpecLLM()
    pm, fda = _backends()
    r = asyncio.run(track2.resolve_claim({"id": "c011", "compound": "BPC-157", "claim": "supports gut health"},
                                         llm=llm, settings=Settings(), cache=Cache(tmp_path), pubmed=pm, fda=fda))
    assert r["verdict"] == "not_a_factual_claim" and r["cited_ids"] == [] and llm.calls == 1
    assert not pm.http.calls  # no search spent on a claim no document can settle


def test_claim_label_uses_text_for_adhoc_claims():
    from research_agent.peptide.catalog import claim_label
    assert claim_label(Claim("tendon", "x")) == "Tendon / ligament healing"
    assert claim_label(Claim("claim_c008", "Melanotan II has caused harm.")) == "Melanotan II has caused harm."


# --- search depth: primary evidence buried by relevance ranking (the GHK-Cu case) ---------------------------------

PAPERS["3001"] = dict(title="GHK-Cu loaded nanogel for wounds.", abstract=["A GHK-Cu hydrogel with silver healed wounds."],
                      types=["Journal Article"], mesh=["Animals", "Mice"], authors=[("Form", "A")])
PAPERS["3002"] = dict(title="GHK-Cu and rat wound healing.", abstract=["GHK-Cu increased collagen in rat wounds."],
                      types=["Journal Article"], mesh=["Animals", "Rats"], authors=[("Maquart", "F")])
PAPERS["3003"] = dict(title="Topical GHK-Cu in diabetic ulcers: a trial.",
                      abstract=["GHK-Cu gel improved ulcer closure versus vehicle in patients."],
                      types=["Journal Article"], mesh=[], authors=[("Mulder", "G")])
FINDINGS["3001"] = [Finding(claim_id="wound", stance="supports", species="mice", sentence_ids=[1],
                            peptide_alone=False)]
FINDINGS["3002"] = [_f("wound", "supports", "rats", [1])]
FINDINGS["3003"] = [_f("wound", "supports", "patients", [1])]


class RankedHTTP(FakeHTTP):
    """GHK-Cu primary results ranked [formulation, rat study, ..., human trial]; the human trial only surfaces
    first when the query asks for human-study words."""

    def __init__(self, with_human_trial=True):
        super().__init__()
        self.human = with_human_trial

    async def get_json(self, url, params=None, label=""):
        params = params or {}
        term = params.get("term", "")
        if "esearch" in url and "GHK" in term and '"case reports"[pt]' not in term:
            if "patients[tiab]" in term:
                ids = ["3003"] if self.human else []
            elif "NOT (review" in term:
                ids = ["3001", "3002"] + (["3003"] if self.human else [])
            else:
                ids = ["3001"]
            return {"esearchresult": {"idlist": ids[: int(params.get("retmax", 20))], "count": str(len(ids))}}
        return await super().get_json(url, params, label)


def _ghk(tmp_path, http):
    pm = PubMedBackend(http)
    pm.spaced.interval = 0
    fda = OpenFDABackend(http)
    fda.spaced.interval = 0
    pep = Peptide("ghk-cu", "GHK-Cu", terms=("GHK-Cu",), claims=(Claim("wound", "GHK-Cu heals wounds."),))
    asyncio.run(run_audit([pep], llm=FakeLLM(), settings=Settings(), out_dir=tmp_path, pubmed=pm, fda=fda,
                          per_claim=1, log=lambda *_: None, lessons=()))
    return next(csv.DictReader((tmp_path / "cells.csv").open(encoding="utf-8")))


def test_deepens_when_first_page_has_no_primary_finding(tmp_path):
    cell = _ghk(tmp_path, RankedHTTP(with_human_trial=False))
    assert cell["verdict"] == "animal_only"  # the rat study on page 2 was read
    assert cell["primary_read"] == "2" and cell["primary_hits"] == "2"


def test_human_search_surfaces_a_low_ranked_trial(tmp_path):
    cell = _ghk(tmp_path, RankedHTTP(with_human_trial=True))
    assert cell["verdict"] == "limited_human" and cell["best_level"] in ("human_observational", "human_case")


def test_no_primary_source_note_states_search_depth(tmp_path):
    saved = FINDINGS["3002"]
    FINDINGS["3002"] = [Finding(claim_id="wound", stance="supports", species="rats", sentence_ids=[1],
                                basis="background")]
    try:
        cell = _ghk(tmp_path, RankedHTTP(with_human_trial=False))
    finally:
        FINDINGS["3002"] = saved
    assert cell["verdict"] == "no_primary_source"
    assert cell["note"].startswith("No primary study among the top 2 of 2 primary PubMed results")
