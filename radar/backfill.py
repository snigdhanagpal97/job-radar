"""Phase 6: full backlog -> CSV for a Google Sheet, plus the coverage report."""
import csv
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone

import yaml

from radar import bank
from radar.config import DATA, OUT
from radar.digest import _company_index, _h1b
from radar.geo import is_us
from radar.normalize import company_norm, west_coast_rank
from radar.sources import load_universe, source_id

def _watchlist():
    """data/watchlist.yaml: `sanity` companies that must poll successfully, `known_roles` the report must find."""
    p = DATA / "watchlist.yaml"
    w = yaml.safe_load(p.read_text()) if p.exists() else {}
    roles = [(r["label"], r["company"], r["title_regex"], r.get("location_regex")) for r in w.get("known_roles") or []]
    return w.get("sanity") or [], roles


COLUMNS = ["section", "company", "industry", "title", "function", "location", "pay", "deadline", "h1b", "fit_score", "eligibility",
           "resume_to_use", "top_edits", "keywords", "apply_link", "first_seen_et", "sources", "dont_reapply", "applied?"]


def _applied():
    data = yaml.safe_load((DATA / "applied.yaml").read_text()) or {}
    out = defaultdict(list)
    for a in data.get("applied", []):
        out[company_norm(a["company"])].extend(a.get("roles") or ["*"])
    return out


def rows(con, where="backlog=1", args=(), section="backlog"):
    """CSV rows for any slice of jobs (backlog sheet, daily digest CSV, newly covered list). US only, sorted."""
    comps = _company_index()
    applied = _applied()
    out = []
    for r in con.execute(f"SELECT * FROM jobs WHERE prefilter=1 AND classification IS NOT NULL AND ({where})", args).fetchall():
        j = dict(r)
        if not is_us(j["location"]):
            continue
        c = json.loads(j["classification"])
        a = json.loads(j["advice"]) if j["advice"] else None
        edits = "use base as is"
        if a and a.get("swaps"):
            edits = "; ".join(f"swap {s['remove_code']} for {s['add_code']}" + (" (UNVERIFIED)" if s.get("unverified") else "")
                              for s in a["swaps"])
        pats = applied.get(j["company_norm"], [])
        dont = "YES: already applied to this company" if "*" in pats else (
            "YES: already applied to this role" if any(p.lower() in j["title"].lower() for p in pats) else "")
        srcs = [s["source"] for s in con.execute("SELECT source FROM sightings WHERE job_key=?", (j["job_key"],))]
        out.append({
            "company": j["company"], "industry": (comps.get(j["company_norm"]) or {}).get("industry", ""),
            "title": j["title"], "function": c["function"], "location": j["location"] or "",
            "pay": j["pay"] or c.get("pay") or "", "deadline": j["deadline"] or c.get("deadline") or "",
            "h1b": _h1b(j, comps), "fit_score": c["fit_score"],
            "eligibility": {"eligible": "eligible", "eligible_low": "low confidence", "probably_not": "probably not eligible"}[c["bucket"]],
            "resume_to_use": bank.BASES.get(a["base"], "") + (f" ({a['base_note']})" if a and a.get("base_note") else "") if a else "",
            "top_edits": edits if a else "", "keywords": ", ".join(a.get("keywords", [])) if a else "",
            "apply_link": j["url"] or "", "first_seen_et": j["first_seen_at"][:16].replace("T", " "),
            "sources": ", ".join(sorted(set(srcs))), "dont_reapply": dont, "applied?": "", "section": section,
            "_west": west_coast_rank(j["location"]), "_bucket": c["bucket"],
        })

    today = datetime.now(timezone.utc).date().isoformat()

    def key(r):
        dl = r["deadline"] if re.match(r"\d{4}-\d{2}-\d{2}", r["deadline"] or "") else "9999"
        if dl < today:
            r["eligibility"] += " (deadline passed)"
            return (3, dl, r["_west"], -int(r["fit_score"]))
        rank = {"eligible": 0, "eligible_low": 1, "probably_not": 2}[r["_bucket"]]
        return (rank, dl, r["_west"], -int(r["fit_score"]))
    return sorted(out, key=key)


def write_csv(rs, path=None):
    OUT.mkdir(exist_ok=True)
    path = path or OUT / "backlog.csv"
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rs)
    return path


def coverage(con, run_at: str):
    SANITY, KNOWN_ROLES = _watchlist()
    uni = load_universe()
    runs = {}
    for r in con.execute("SELECT * FROM source_runs WHERE run_at <= ? AND run_at >= datetime(?, '-3 days') ORDER BY run_at",
                         (run_at, run_at)):
        runs[r["source"]] = dict(r)  # latest wins: Workday companies rotate across runs
    by_ind, by_ats = Counter(), Counter()
    polled_ok, failed, sanity = [], [], {}
    for c in uni:
        sid = source_id(c) if c.get("ats") and c.get("token") else None
        r = runs.get(sid) if sid else None
        if r:
            by_ind[c["industry"]] += 1
            by_ats[c["ats"]] += 1
            (polled_ok if r["ok"] else failed).append((c["name"], c["ats"], r["error"] or "", r["n_jobs"]))
        if c["name"] in SANITY:
            sanity[c["name"]] = ("PASS" if r and r["ok"] and r["n_jobs"] > 0 else "FAIL",
                                 f"{c.get('ats') or 'no ATS'}: " + (f"{r['n_jobs']} intern-search jobs" if r and r["ok"] else (r["error"] if r else c["status"])))
    manual = [c for c in uni if c["status"] != "ok" and c["status"] != "unverified"]
    known = []
    for label, co, tpat, lpat in KNOWN_ROLES:
        hits = [dict(r) for r in con.execute("SELECT company, title, location, url FROM jobs WHERE company_norm LIKE ?", (f"%{company_norm(co)}%",))
                if re.search(tpat, r["title"], re.I) and (not lpat or re.search(lpat, r["location"] or "", re.I))]
        known.append((label, "PASS" if hits else "FAIL", hits[0] if hits else None))
    return {"by_industry": by_ind, "by_ats": by_ats, "polled_ok": polled_ok, "failed": failed, "sanity": sanity,
            "manual": manual, "known": known, "universe": len(uni)}


def coverage_md(cov) -> str:
    L = [f"# Coverage report ({datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC)", "",
         f"Universe: {cov['universe']} companies. Polled this run: {len(cov['polled_ok']) + len(cov['failed'])}"
         f" ({len(cov['polled_ok'])} OK, {len(cov['failed'])} failed). No working endpoint: {len(cov['manual'])}.", "",
         "## Sanity-check list", "", "| Company | Result | Detail |", "|---|---|---|"]
    L += [f"| {k} | {v[0]} | {v[1]} |" for k, v in cov["sanity"].items()]
    L += ["", "## Known roles", "", "| Role | Result | Match |", "|---|---|---|"]
    L += [f"| {l} | {r} | {(h['title'] + ' (' + (h['location'] or '') + ')') if h else ''} |" for l, r, h in cov["known"]]
    L += ["", "## Polled by industry", "", "| Industry | Companies |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in cov["by_industry"].most_common()]
    L += ["", "## Polled by ATS", "", "| ATS | Companies |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in cov["by_ats"].most_common()]
    L += ["", "## Failed sources", "", "| Company | ATS | Error |", "|---|---|---|"]
    L += [f"| {n} | {a} | {e[:100]} |" for n, a, e, _ in sorted(cov["failed"])]
    L += ["", "## No working careers endpoint (check by hand)", "", "| Company | Industry | What we found | Careers page |", "|---|---|---|---|"]
    L += [f"| {c['name']} | {c['industry']} | {c['status']} | {c.get('careers_url') or ''} |" for c in sorted(cov["manual"], key=lambda c: c["name"])]
    return "\n".join(L) + "\n"
