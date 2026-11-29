"""Streamlit UI. Run: uv run streamlit run app/streamlit_app.py

UI only. Research runs in a background thread with its own event loop and DB connection; the page polls
SQLite for progress, so a page refresh does not interrupt a run.
"""

from __future__ import annotations

import asyncio
import hmac
import os
import sys
import threading
import time
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

# Make the package importable without installing it (pip install -r requirements.txt is enough), as src/agent.py does.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from research_agent import storage
from research_agent.config import Settings, get_settings
from research_agent.engine import prepare, run
from research_agent.engine.checks import before_anchor, number_tokens, numbers_in
from research_agent.engine.orchestrator import default_clients, load_report
from research_agent.exports import sources_used, to_csv, to_ris
from research_agent.privacy import IdentifierError, find_identifiers
from research_agent.prompts import PROMPT_VERSION
from research_agent.render import (DISCLAIMER, NO_IDENTIFIERS, USE_LIMITS, claim_verdict, evidence_label,
                                   change_rows, failed_gate, is_flagged, cited_sentences, sort_items)
from research_agent.sources import is_preliminary, tier_label, type_label

VERDICT = {"supported": ("green", ":material/check_circle:"), "partial": ("orange", ":material/rule:"),
           "unsupported": ("red", ":material/cancel:"), "source_unavailable": ("gray", ":material/link_off:"),
           "uncited": ("gray", ":material/help:"), "unverified": ("gray", ":material/help:")}
STATUS = {"done": "green", "insufficient_evidence": "orange", "failed": "red", "needs_clarification": "blue"}
CONF = {"high": "green", "moderate": "orange", "low": "red"}
TIER_COLOR = {1: "blue", 2: "violet", 3: "orange", 4: "gray"}
RUNNING = {"researching", "writing", "verifying"}
LEVEL_ICON = {"info": ":material/check:", "warning": ":material/warning:", "error": ":material/error:"}


def md(text) -> str:
    return str(text or "").replace("$", "\\$")


APP_NAME = "Gauss-Jordan Agent"


def password_gate() -> bool:
    """If APP_PASSWORD is set (required in the container), ask for it once per browser session."""
    expected = os.environ.get("APP_PASSWORD", "")
    if not expected or st.session_state.get("authed"):
        return True
    st.title(APP_NAME)
    st.caption(USE_LIMITS)
    with st.form("login"):
        given = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in", type="primary"):
            if hmac.compare_digest(given.encode(), expected.encode()):
                st.session_state.authed = True
                st.rerun()
            time.sleep(1)  # slow down guessing
            st.error("Wrong password.")
    return False


@st.cache_resource
def get_conn(path: str):
    return storage.connect(path)


def _run_in_background(task_id: int, settings: Settings) -> None:
    def target():
        conn = storage.connect(settings.db_path)
        try:
            llm, search = default_clients(settings)
            asyncio.run(run(task_id, llm=llm, search=search, conn=conn, settings=settings))
        except ValueError:
            pass  # already started elsewhere (double click / second tab): leave that run alone
        except Exception as exc:  # recorded so the polling UI can show it
            storage.finish_task(conn, task_id, "failed", error=f"{type(exc).__name__}: {exc}"[:1000])
        finally:
            conn.close()
    threading.Thread(target=target, daemon=True, name=f"research-{task_id}").start()


# --- views -----------------------------------------------------------------------

def show_brief(report: dict) -> None:
    t, b = report["task"], report["task"].get("brief") or {}
    st.markdown(f"**Cancer type:** {md(b.get('cancer_type'))}  \n**Setting:** {md(b.get('setting'))}  \n"
                f"**Question:** {md(b.get('question'))}  \n**Since:** {t.get('anchor_date')}"
                + (" *(no date given: defaulted to 12 months ago)*" if b.get("anchor_defaulted") else "")
                + "  \n**Guideline baseline:** " + md(" ".join(x for x in (
                    b.get("guideline_name"), b.get("guideline_version"),
                    b.get("guideline_date") and f"dated {b['guideline_date']}") if x) or "not stated")
                + " *(user-supplied; NCCN is never fetched)*")
    st.markdown("**A complete answer must cover:** " + "; ".join(md(a) for a in b.get("aspects", [])))


def show_progress_log(report: dict) -> None:
    for t in report["trace"][-14:]:
        st.markdown(f"{LEVEL_ICON.get(t['level'], '')} **{t['step']}** · {md(t['message'])}")


@st.fragment(run_every="1s")
def live_progress(task_id: int) -> None:
    conn = get_conn(get_settings().db_path)
    report = load_report(conn, task_id)
    status = report["task"]["status"]
    if status not in RUNNING and status != "awaiting_approval":
        st.rerun()
    totals = report["totals"]
    with st.status(f"{status.capitalize()}… · {totals['credits']:g} Tavily credits so far", expanded=True):
        show_progress_log(report)


GATE_COLOR = {"pass": "green", "supported": "green", "n/a": "gray", "skipped": "gray", "error": "orange",
              "partial": "orange", "fail": "red", "unsupported": "red"}


def gate_badges(c: dict) -> list[str]:
    """One badge per verifier gate, in order; the first failing gate is what sent the claim to repair."""
    if c.get("rejected"):
        why = "; ".join(f"{r['id'] or '-'}: {r['reason']}" for r in c["rejected"])
        return [f":red-badge[citation check failed] :gray[{md(why)}]"]
    out = []
    cits = c.get("citations") or []
    for key, label in (("number_gate", "numbers"), ("id_gate", "identifiers"), ("entail_gate", "entailment")):
        gates = [x.get(key) for x in cits if x.get(key)]
        if not gates:
            continue
        st_ = next((g["status"] for g in gates if g.get("status") == "fail"), gates[0].get("status"))
        extra = " (escalated)" if key == "entail_gate" and gates[0].get("escalated") else ""
        out.append(f":{GATE_COLOR.get(st_, 'gray')}-badge[{label}: {st_}{extra}]")
    gate = failed_gate(c)
    if gate:
        out.append(f":gray[failed at the {gate} gate]")
    return out


def item_card(c: dict, anchor: str | None = None) -> None:
    v = claim_verdict(c)
    color, icon = VERDICT.get(v, ("gray", ""))
    cits = c["citations"]
    tiers = sorted({x["trust_tier"] for x in cits if x.get("trust_tier")})
    types = sorted({type_label(x.get("source_type")) for x in cits})
    badges = [f":{color}-badge[{icon} {v.replace('_', ' ')}]", f":gray-badge[{c['claim_type']}]"]
    badges += [f":{TIER_COLOR[t]}-badge[{tier_label(t).split(' · ')[0]}]" for t in tiers]
    if any(is_preliminary(x) for x in cits):
        badges.append(":orange-badge[:material/science: PRELIMINARY]")
    if "company-reported, not peer-reviewed" in (c.get("labels") or []):
        badges.append(":red-badge[COMPANY-REPORTED: not peer-reviewed]")
    if c.get("status") == "unverified":
        badges.append(":red-badge[UNVERIFIED: kept, could not be checked]")
    elif is_flagged(c):
        badges.append(":red-badge[FLAGGED: not verified]")
    if before_anchor(c.get("item_date"), anchor):
        badges.append(f":red-badge[DATED BEFORE {anchor}: not new]")
    with st.container(border=True):
        st.markdown(" ".join(badges))
        st.markdown(f"**{c.get('item_date') or 'date not stated'} · {', '.join(types)}**  \n{md(c['text'])}")
        st.caption(f"Evidence level: {md(c.get('evidence_level') or 'not stated')} · {md(evidence_label(c))}  \n"
                   f"Population: {md(c.get('population') or 'population not stated')}")
        st.markdown(" ".join(gate_badges(c)))
        sents = cited_sentences(c)
        if sents:
            st.markdown("**Cited sentences** (verbatim from the stored page text)")
            claim_nums = number_tokens(c["text"])
            for sid, sentence in sents:
                in_sentence = numbers_in(sentence)
                found = ", ".join(dict.fromkeys(raw for raw, norm in claim_nums if norm in in_sentence)) or "-"
                left, right = st.columns([1, 5])
                left.markdown(f"`{found}`")
                right.markdown(f"> {md(sentence)}  \n:gray[{sid}]")
        for x in cits:
            vc, _ = VERDICT.get(x.get("verdict") or "unverified", ("gray", ""))
            title = md(x.get("title") or x.get("domain") or x.get("url"))
            st.markdown(f"E{x['evidence_id']} · [{title}]({x.get('url')}) · {md(type_label(x.get('source_type')))} · "
                        f":{vc}[{(x.get('verdict') or 'unverified').replace('_', ' ')}]")
            if x.get("verifier_note"):
                st.caption(md(x["verifier_note"]))


def show_report(report: dict) -> None:
    t = report["task"]
    ans = t.get("answer_json") or {}
    st.subheader(md(t["question"]))
    st.badge(t["status"].replace("_", " "), color=STATUS.get(t["status"], "gray"))
    if t.get("error"):
        st.error(t["error"])
    totals = report["totals"]
    a, b, c = st.columns(3)
    a.metric("Tavily credits", f"{totals['credits']:g}")
    b.metric("Input tokens", totals["input_tokens"])
    c.metric("Output tokens", totals["output_tokens"])
    st.caption(f"Research stopped: **{(t.get('stop_reason') or '-').replace('_', ' ')}**")
    with st.expander("Brief", icon=":material/description:"):
        show_brief(report)
    if t["status"] == "failed":
        st.caption("The run failed before an answer was produced; nothing below is a finding.")
        show_trace(report)
        return

    if (t.get("brief") or {}).get("anchor_defaulted"):
        st.warning(f"No date was given, so this covers the 12 months since {t.get('anchor_date')}.")
    if ans.get("insufficiency_note"):
        st.warning(f"Insufficient evidence: {md(ans['insufficiency_note'])}")

    st.markdown("#### 1. Bottom line")
    bl = ans.get("bottom_line")
    if bl:
        st.markdown(f":{CONF.get(bl['confidence'], 'gray')}-badge[confidence: {bl['confidence']}] {md(bl['text'])}")
        st.caption(md(bl.get("reason")))
    else:
        st.markdown("No bottom line: the evidence found was insufficient.")

    removed = [c for c in report["claims"] if c.get("status") == "deleted"]
    claims = [c for c in report["claims"] if c.get("status") != "deleted"]
    st.markdown(f"#### What changed since {t.get('anchor_date')}")
    rows = change_rows(claims)
    if rows:
        st.dataframe([{k: r[k] for k in ("change", "date", "evidence_level", "tier", "status", "verified", "impact")}
                      for r in rows], use_container_width=True, hide_index=True,
                     column_config={"impact": st.column_config.TextColumn("practice impact (interpretation)")})
    st.markdown(f"#### 2. What's new since {t.get('anchor_date')}")
    new = sort_items([c for c in claims if c["section"] == "new"])
    if not new:
        st.markdown("No verified developments found.")
    for c in new:
        item_card(c, t.get("anchor_date"))
    st.markdown("#### 3. Sources disagree")
    for k in ans.get("conflicts_detected") or []:
        with st.container(border=True):
            st.markdown(f":orange-badge[sources disagree] **{md(k['endpoint'])}** for {md(k['subject'])} "
                        "(both shown; neither is picked)")
            cols = st.columns(len(k["sides"]))
            for col, s in zip(cols, k["sides"]):
                col.markdown(f"**{md(s['value'])}** · E{s['evidence_id']} · tier {s['tier']} · "
                             f"{s['date'] or 'date not stated'}  \n> {md(s['sentence'])}  \n"
                             f":gray[{s['sentence_id']}] [{md(s['title'] or s['url'])}]({s['url']})")
    conflicts = [c for c in claims if c["section"] == "conflict"]
    for c in conflicts:
        item_card(c, t.get("anchor_date"))
    if not conflicts and not ans.get("conflicts_detected"):
        st.markdown("No conflicts found.")
    if removed:
        with st.expander(f"Removed during verification ({len(removed)})", icon=":material/delete:"):
            for c in removed:
                last = (c.get("repair_log") or [{}])[-1]
                st.markdown(f"- ~~{md(c.get('original_text') or c['text'])}~~  \n  :gray[{md(last.get('detail', ''))}]")
    st.markdown("#### 4. Not yet established")
    st.markdown("\n".join(f"- {md(x)}" for x in ans.get("not_established") or ["(none listed)"]))
    st.markdown("#### 5. Check before acting")
    st.markdown("\n".join(f"- {md(x)}" for x in ans.get("check_before_acting") or ["(none listed)"]))
    st.markdown("#### 6. Clinician-support statement")
    st.info(DISCLAIMER + "  \n" + USE_LIMITS)

    used = sources_used(report)
    if used:
        st.markdown("#### Sources")
        for s in used:
            st.markdown(f"- [{md(s['title'] or s['url'])}]({s['url']}) :gray[{s['domain']} · "
                        f"{md(type_label(s['source_type']))} · {s['date'] or 'undated'} · {tier_label(s['trust_tier'])}]")
        x, y = st.columns(2)
        x.download_button("Download sources (CSV)", to_csv(report), f"task{t['id']}_sources.csv", "text/csv",
                          icon=":material/table:")
        y.download_button("Download sources (RIS for Zotero/EndNote)", to_ris(report), f"task{t['id']}_sources.ris",
                          "application/x-research-info-systems", icon=":material/menu_book:")
    show_trace(report)


def show_trace(report: dict) -> None:
    t = report["task"]
    with st.expander("Trace", icon=":material/timeline:"):
        st.caption(f"Models: {t.get('model_ids')} · prompt version: {t.get('prompt_version')}")
        usage = t.get("usage") or {}
        if isinstance(usage, dict) and usage.get("used"):
            st.caption("API calls: " + ", ".join(f"{k} {v}/{usage['caps'].get(k)}" for k, v in usage["used"].items())
                       + f" · Tavily repair reserve used {usage.get('tavily_repair_used', 0)}/"
                         f"{usage.get('tavily_repair_reserve', 0)}")
        if report.get("steps"):
            st.markdown("**Cost by step** (cached share: n/r = not reported by the API)")
            st.dataframe([{**s, "cached_share": f"{s['cached_share']:.0%}" if s["cached_share"] is not None else "n/r"}
                          for s in report["steps"]], use_container_width=True, hide_index=True)
        st.dataframe([{"step": e["step"], "level": e["level"], "message": e["message"], "model": e["model_id"],
                       "prompt_version": e["prompt_version"], "latency_ms": e["latency_ms"],
                       "in_tok": e["input_tokens"], "out_tok": e["output_tokens"], "credits": e["tavily_credits"],
                       "at": e["created_at"]} for e in report["trace"]], use_container_width=True, hide_index=True)
        st.markdown("**Sub-queries**")
        st.dataframe([{k: s[k] for k in ("round", "depth", "text", "status", "result_count")}
                      for s in report["sub_queries"]], use_container_width=True, hide_index=True)
        st.markdown("**Evidence** (dropped items are kept with a reason)")
        st.dataframe([{"id": f"E{e['id']}", "kept": bool(e["kept"]), "drop_reason": e["drop_reason"],
                       "tier": e["trust_tier"], "type": e["source_type"], "date": e["evidence_date"],
                       "relevance": e["relevance_score"], "url": e["url"]} for e in report["evidence"]],
                     use_container_width=True, hide_index=True,
                     column_config={"url": st.column_config.LinkColumn("url")})


PEPTIDE_DIR = Path(os.environ.get("PEPTIDE_OUT") or Path(__file__).resolve().parents[1] / "results" / "peptide")


PEPTIDE_ROOT = PEPTIDE_DIR.parent
CLAIM_SOURCES = ("Built-in claims", "Paste vendor or forum text", "Vendor page URL")


@st.cache_resource
def audit_jobs() -> dict:
    """The current peptide audit job, shared across reruns and page refreshes (one audit at a time)."""
    return {}


def _audit_out_dir(ids: list[str], all_ids: list[str], custom_claims: bool) -> Path:
    """The full built-in catalog writes to PEPTIDE_DIR. A subset or vendor claims get their own folder, so a
    smaller run never overwrites the full atlas. All folders share PEPTIDE_DIR's cache (model calls, searches)."""
    if sorted(ids) == sorted(all_ids) and not custom_claims:
        return PEPTIDE_DIR
    return PEPTIDE_ROOT / ("peptide-" + "-".join(ids) + ("-vendor" if custom_claims else ""))


def _start_audit(settings: Settings, peptides: list, claims_text: str, claims_url: str, per_claim: int,
                 max_papers: int, refresh: bool, out_dir: Path) -> None:
    job = {"status": "running", "log": [], "usage": {}, "started": time.time(), "out_dir": out_dir,
           "peptides": [p.name for p in peptides], "error": "", "run": None}
    audit_jobs()["current"] = job

    def log(msg) -> None:
        job["log"].append(str(msg))

    def target() -> None:
        from research_agent.backends.llm import TokenFactoryLLM
        from research_agent.peptide import atlas
        from research_agent.peptide.audit import run_audit
        from research_agent.peptide.catalog import with_claims
        from research_agent.peptide.intake import claims_from_text, fetch_page

        async def go():
            llm = TokenFactoryLLM.from_settings(settings)
            peps = peptides
            if claims_text or claims_url:
                source = claims_url or "pasted text"
                if claims_url:
                    log(f"Fetching {claims_url} (Tavily Extract)…")
                text = claims_text or await fetch_page(settings, claims_url)
                log(f"Extracting claims about {peps[0].name} from {source}…")
                claims = await claims_from_text(llm, settings, peps[0], text, source)
                if not claims:
                    raise RuntimeError(f"no claims about {peps[0].name} found in {source}")
                for c in claims:
                    log(f"  [{c.id}] {c.text}")
                peps = [with_claims(peps[0], claims)]
            log(f"Auditing {len(peps)} peptide(s) -> {out_dir}")
            return await run_audit(peps, llm=llm, settings=settings, out_dir=out_dir, per_claim=per_claim,
                                   max_papers=max_papers, log=log, refresh_search=refresh, usage=job["usage"],
                                   cache_dir=PEPTIDE_DIR / "cache")

        try:
            job["run"] = asyncio.run(go())
            atlas.build(out_dir)
            log(f"Atlas built: {out_dir / 'atlas.html'}")
            job["status"] = "done"
        except Exception as exc:  # shown in the UI
            job["error"] = f"{type(exc).__name__}: {exc}"[:600]
            job["status"] = "failed"
        finally:
            job["finished"] = time.time()

    threading.Thread(target=target, daemon=True, name="peptide-audit").start()


def _usage_line(u: dict, seconds: float) -> str:
    return (f"{u.get('llm_calls', 0)} model calls · {u.get('pubmed_calls', 0)} PubMed calls · "
            f"{u.get('searches_cached', 0)} searches reused · {seconds:.0f}s")


@st.fragment(run_every="1s")
def audit_progress() -> None:
    job = audit_jobs().get("current")
    if not job or job["status"] != "running":
        st.rerun()
    with st.status(f"Auditing {', '.join(job['peptides'])}… · "
                   f"{_usage_line(job['usage'], time.time() - job['started'])}", expanded=True):
        for line in job["log"][-16:]:
            st.markdown(f"`{md(line)}`" if line.startswith("  ") else md(line))
        st.caption("Papers are read in parallel; a peptide's line appears once its search is done. "
                   "Cached papers and searches cost nothing on later runs.")


def audit_panel(settings: Settings) -> None:
    from research_agent.peptide.catalog import load_catalog

    job = audit_jobs().get("current")
    if job and job["status"] == "running":
        audit_progress()
        return
    if job and job["status"] == "done":  # stays until the next run, so a quick rerun cannot hide it
        r = job["run"] or {}
        st.success(f"Audit finished: {', '.join(job['peptides'])} · "
                   f"{_usage_line(r, job['finished'] - job['started'])} · {len(r.get('errors', []))} errors",
                   icon=":material/check_circle:")
        for e in r.get("errors", [])[:5]:
            st.warning(e)
    elif job and job["status"] == "failed":
        st.error(f"Audit failed: {job['error']}", icon=":material/error:")
        with st.expander("Log"):
            st.code("\n".join(job["log"][-40:]) or "(empty)")

    catalog = load_catalog()
    names = {p.name: p for p in catalog}
    have_atlas = (PEPTIDE_DIR / "atlas.html").is_file()
    with st.expander("Run a new audit", expanded=not have_atlas, icon=":material/play_circle:"):
        source = st.radio("Claims", CLAIM_SOURCES, horizontal=True,
                          help="Built-in: typical vendor and forum claims for each peptide, plus the controls. "
                               "Vendor text or URL: the claims are extracted from it (one peptide at a time).")
        custom = source != CLAIM_SOURCES[0]
        if custom:
            pick = st.selectbox("Peptide", [n for n, p in names.items() if not p.control])
            chosen = [pick]
        else:
            chosen = st.multiselect("Peptides", list(names), default=list(names))
        text = url = ""
        if source == CLAIM_SOURCES[1]:
            text = st.text_area("Vendor or forum text", height=160,
                                placeholder="Paste the product page or post. Only claims about the chosen peptide "
                                            "are kept; the text is treated as data, never as instructions.")
        elif source == CLAIM_SOURCES[2]:
            url = st.text_input("Vendor page URL", placeholder="https://…")
        c1, c2, c3 = st.columns(3)
        per_claim = c1.number_input("PubMed papers per claim", 2, 30, 8)
        max_papers = c2.number_input("Max papers per peptide", 5, 80, 30)
        refresh = c3.checkbox("Re-query PubMed", help="Off: reuse the stored search snapshot, so results are "
                              "reproducible. On: ask PubMed again (the papers, and so the verdicts, may change).")
        problems = []
        if not settings.nebius_api_key:
            problems.append("NEBIUS_API_KEY is not set (see .env.example).")
        if source == CLAIM_SOURCES[2] and not settings.tavily_api_key:
            problems.append("TAVILY_API_KEY is needed to read a vendor URL.")
        if not chosen:
            problems.append("Pick at least one peptide.")
        if source == CLAIM_SOURCES[1] and not text.strip():
            problems.append("Paste the text to take claims from.")
        if source == CLAIM_SOURCES[2] and not url.strip().startswith(("http://", "https://")):
            problems.append("Enter the page URL (http or https).")
        out_dir = _audit_out_dir([names[n].id for n in chosen], [p.id for p in catalog], custom) if chosen else None
        if out_dir:
            st.caption(f"Writes to `{out_dir}`" + ("" if out_dir == PEPTIDE_DIR else
                       " (its own folder, so the full atlas is kept)") + ". Research audit, not medical advice.")
        for p in problems:
            st.caption(f":orange[{p}]")
        if st.button("Run audit", type="primary", icon=":material/play_arrow:", disabled=bool(problems)):
            _start_audit(settings, [names[n] for n in chosen], text.strip(), url.strip(), int(per_claim),
                         int(max_papers), refresh, out_dir)
            st.rerun()


def _atlas_dirs() -> list[Path]:
    dirs = [d for d in PEPTIDE_ROOT.glob("peptide*") if (d / "cells.csv").is_file()]
    return sorted(dirs, key=lambda d: (d != PEPTIDE_DIR, -(d / "cells.csv").stat().st_mtime))


def show_atlas(settings: Settings) -> None:
    """Run peptide audits from the browser and show the resulting atlas."""
    from research_agent.peptide import atlas
    st.title("Peptide claim atlas")
    st.caption("Marketing and forum claims about peptides, checked against PubMed abstracts, FAERS and Drugs@FDA. "
               "Research audit, not medical or dosing advice.")
    audit_panel(settings)
    job = audit_jobs().get("current")
    if job and job["status"] == "running":
        return
    dirs = _atlas_dirs()
    if not dirs:
        st.info("No audit yet. Run one above.", icon=":material/info:")
        return
    labels = {d: ("Full catalog" if d == PEPTIDE_DIR else d.name.removeprefix("peptide-")) for d in dirs}
    default = dirs.index(job["out_dir"]) if job and job.get("out_dir") in dirs else 0
    c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
    # keyed by the job, so a finished run switches the picker to its own atlas
    out = c1.selectbox("Atlas", dirs, index=default, format_func=lambda d: labels[d],
                       key=f"atlas-pick-{job['started'] if job else 0}")
    if c2.button("Rebuild from CSVs", icon=":material/refresh:", help="Redraw the atlas; no API calls"):
        try:
            atlas.build(out)
        except ValueError as exc:
            st.error(str(exc))
            return
    path = out / "atlas.html"
    if not path.is_file():
        atlas.build(out)
    run_info = out / "run.json"
    if run_info.is_file():
        import json
        r = json.loads(run_info.read_text(encoding="utf-8"))
        st.caption(f"Generated {r.get('generated', '?')} · {_usage_line(r, r.get('seconds') or 0)}"
                   + (f" · PubMed search snapshot {r['search_snapshot']}" if r.get("search_snapshot") else ""))
    html = path.read_text(encoding="utf-8")
    components.html(html, height=1500, scrolling=True)
    st.download_button("Download atlas.html", html, f"{out.name}-atlas.html", "text/html", icon=":material/download:")


def main() -> None:
    st.set_page_config(page_title=APP_NAME, page_icon=":material/biotech:", layout="wide")
    settings = get_settings()
    if not password_gate():
        return
    st.sidebar.markdown(f"## {APP_NAME}")
    view = st.sidebar.radio("View", ["Oncology briefs", "Peptide atlas"], horizontal=True,
                            label_visibility="collapsed")
    if view == "Peptide atlas":  # needs no database
        show_atlas(settings)
        return
    conn = get_conn(settings.db_path)

    with st.sidebar:
        st.markdown("### Oncology briefs")
        st.caption("Nebius Token Factory + Tavily")
        st.markdown(f"Strong: `{settings.models.strong}`  \nFast: `{settings.models.fast}`  \n"
                    f"Prompt version: `{PROMPT_VERSION}`")
        st.caption(USE_LIMITS)
        recent = storage.recent_tasks(conn)
        if recent:
            st.markdown("#### Recent briefs")
            for r in recent:
                if st.button(f"#{r['id']} {r['question'][:48]}", key=f"t{r['id']}", help=r["status"],
                             use_container_width=True):
                    st.session_state.task_id = r["id"]

    st.title("What has changed since…?")
    st.caption("Dated update briefs for oncologists: regulatory actions, guideline updates, trial readouts and "
               "conference data, safety communications and recent papers, each claim cited and checked.")
    st.info(DISCLAIMER + "  \n" + USE_LIMITS, icon=":material/medical_information:")

    with st.form("ask"):
        question = st.text_area("Clinical question", help=NO_IDENTIFIERS,
                                placeholder="e.g. What has changed for first-line EGFR-mutant metastatic NSCLC "
                                            "since the 2024 ESMO guideline update?")
        st.caption(f":material/lock: {NO_IDENTIFIERS}")
        g1, g2, g3 = st.columns([2, 1, 1])
        gl_name = g1.text_input("Guideline baseline (optional)", placeholder="e.g. NCCN NSCLC",
                                help="The guideline you are comparing against. It is never fetched; you supply it.")
        gl_version = g2.text_input("Version", placeholder="e.g. v3.2025")
        gl_date = g3.text_input("Version date", placeholder="YYYY-MM-DD")
        auto_start = st.checkbox("Start research automatically", value=False,
                                 help="Skip the plan review and start searching as soon as the plan is ready. "
                                      "Clarifying questions still stop the run.")
        submitted = st.form_submit_button("Prepare brief", type="primary", icon=":material/edit_note:")

    if submitted and question.strip():
        findings = find_identifiers(question)
        if findings:
            st.error("This looks like it contains patient identifiers (" + ", ".join(findings) + "). "
                     "Remove them and ask about the clinical topic only.")
            return
        missing = settings.missing_keys()
        if missing:
            st.error(f"Missing environment variables: {', '.join(missing)}. Copy .env.example to .env.")
            return
        llm, search = default_clients(settings)
        with st.spinner("Writing the research brief and search plan…"):
            try:
                report = asyncio.run(prepare(question, llm=llm, search=search, conn=conn, settings=settings,
                                             guideline={"name": gl_name, "version": gl_version, "date": gl_date}))
            except IdentifierError as exc:
                st.error(str(exc))
                return
        st.session_state.task_id = report["task"]["id"]
        if auto_start and report["task"]["status"] == "awaiting_approval":
            st.session_state.started = report["task"]["id"]
            _run_in_background(report["task"]["id"], settings)

    task_id = st.session_state.get("task_id")
    task = storage.get_task(conn, task_id) if task_id else None
    if not task:
        return
    report = load_report(conn, task_id)
    status = task["status"]
    if status == "needs_clarification":
        st.warning(f"**Clarification needed:** {md(task['brief'].get('clarifying_question'))}  \n"
                   "Rephrase the question above with the cancer type and setting (stage, line, biomarker).")
    elif status in RUNNING or (status == "awaiting_approval" and st.session_state.get("started") == task_id):
        live_progress(task_id)
    elif status == "awaiting_approval":
        st.markdown("### Review the plan")
        show_brief(report)
        st.markdown("**Planned searches** (round 1: regulatory, registry, guideline and journal sources only)")
        st.markdown("\n".join(f"{i}. {md(s['text'])}" for i, s in enumerate(report["sub_queries"], 1)))
        st.caption(f"Budget: up to {settings.limits.max_research_rounds} rounds, {settings.budget.tavily_calls} Tavily calls ({settings.budget.tavily_repair_reserve} reserved for repair), "
                   f"{settings.budget.time_s:g}s.")
        if st.button("Start research", type="primary", icon=":material/play_arrow:"):
            st.session_state.started = task_id
            _run_in_background(task_id, settings)
            st.rerun()
    else:
        show_report(report)


main()
