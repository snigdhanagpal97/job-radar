"""Phase 5: weekly miss audit. Roles that reached us ONLY through Tier 2 (alerts / Simplify) in the last 7 days.
Each one points at a company that Tier 1 is not covering, or covering badly."""
import html
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from radar.normalize import company_norm
from radar.sources import load_universe


def tier2_only(con, days=7):
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = con.execute("""
        SELECT j.company, j.title, j.url, j.first_seen_at, GROUP_CONCAT(s.source) AS sources
        FROM jobs j JOIN sightings s ON s.job_key = j.job_key
        WHERE j.prefilter=1 AND j.first_seen_at >= ?
        GROUP BY j.job_key HAVING MIN(s.tier) = 2""", (since,)).fetchall()
    uni = {company_norm(c["name"]): c for c in load_universe()}
    by_co = defaultdict(list)
    for r in rows:
        by_co[r["company"]].append(dict(r))
    out = []
    for co, roles in sorted(by_co.items(), key=lambda kv: -len(kv[1])):
        u = uni.get(company_norm(co))
        status = "not in universe" if not u else f"{u.get('ats') or 'no ATS'} ({u['status']})"
        out.append({"company": co, "n": len(roles), "status": status, "roles": roles})
    return out


def html_section(items):
    if not items:
        return "<h3>Weekly miss audit</h3><p style='font-size:13px'>Every role this week was also found by Tier 1 polling.</p>"
    rows = "".join(
        f"<li><b>{html.escape(i['company'])}</b>: {i['n']} role(s) seen only via alerts/Simplify. Tier 1 status: {html.escape(i['status'])}."
        f" e.g. <a href='{html.escape(i['roles'][0]['url'] or '')}'>{html.escape(i['roles'][0]['title'])}</a></li>" for i in items)
    return ("<h3>Weekly miss audit</h3><div style='font-size:13px'>Companies to add to Tier 1 polling "
            f"(roles reached us only through Tier 2 this week):</div><ul style='font-size:13px'>{rows}</ul>")
