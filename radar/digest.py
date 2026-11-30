"""Phase 4: build and send the daily digest. Phase 5: send-once-per-ET-day guard."""
import html
import json
import smtplib
import ssl
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from radar import bank, contacts, health, usage
from radar.config import EMAIL, ET, GMAIL_APP_PASSWORD
from radar.geo import is_us
from radar.normalize import company_norm, west_coast_rank
from radar.sources import load_universe

FUNC_ORDER = ["PM", "PMM", "Strategy", "Ops", "Other"]


def _company_index():
    return {company_norm(c["name"]): c for c in load_universe()}


def _h1b(job, comps):
    c = comps.get(job["company_norm"])
    raw = json.loads(job["raw"]) if job.get("raw") else {}
    if isinstance(raw, dict) and raw.get("sponsorship") in ("Offers Sponsorship",):
        return "Yes (posting)"
    if c and c.get("h1b_sponsor") == "yes":
        return f"Yes ({c.get('h1b_approvals', 0):,} approvals)"
    if c and c.get("h1b_sponsor") == "no":
        return "No record"
    return "Unknown"


def collect(con, since: datetime, until: datetime | None = None, include_backlog=False, late=False):
    if late:  # already-open roles a newly added source found, not yet emailed
        q, args = "SELECT * FROM jobs WHERE prefilter=1 AND backlog=2 AND digested_on IS NULL", []
    else:
        q = ("SELECT * FROM jobs WHERE prefilter=1 AND first_seen_at >= ?" + ("" if include_backlog else " AND backlog=0")
             + (" AND first_seen_at < ?" if until else ""))
        args = [since.astimezone(timezone.utc).isoformat()] + ([until.astimezone(timezone.utc).isoformat()] if until else [])
    comps = _company_index()
    crm = contacts.load()
    roles = []
    for r in con.execute(q, args).fetchall():
        j = dict(r)
        c = json.loads(j["classification"]) if j["classification"] else None
        if not c or not is_us(j["location"]):
            continue
        a = json.loads(j["advice"]) if j["advice"] else None
        sightings = [s["source"] for s in con.execute("SELECT source FROM sightings WHERE job_key=?", (j["job_key"],))]
        j.update(cls=c, adv=a, h1b=_h1b(j, comps), west=west_coast_rank(j["location"]),
                 contacts=crm.get(j["company_norm"], [])[:3], sources=sightings,
                 industry=(comps.get(j["company_norm"]) or {}).get("industry", ""))
        roles.append(j)
    return roles


def sort_key(j):
    fit = j["cls"]["fit_score"]
    return (0 if j["west"] == 0 and fit >= 7 else 1, j["west"], -fit, j["company"].lower())


def _et(iso):
    return datetime.fromisoformat(iso).astimezone(ET).strftime("%a %-I:%M%p ET")


def _role_html(j):
    c, a = j["cls"], j["adv"]
    esc = html.escape
    low = c["confidence"] == "low" or c["bucket"] == "eligible_low"
    tags = []
    if low:
        tags.append('<span style="background:#fff3cd;padding:1px 6px;border-radius:3px">low confidence</span>')
    if c["sponsorship"] in ("no_sponsorship", "citizenship_required"):
        tags.append(f'<span style="background:#f8d7da;padding:1px 6px;border-radius:3px">{esc(c["sponsorship"].replace("_", " "))}</span>')
    if j["tier"] == 2 and all(s.startswith(("alert:", "simplify")) for s in j["sources"]):
        tags.append('<span style="background:#e2e3e5;padding:1px 6px;border-radius:3px">Tier 2 only</span>')
    lines = [
        f'<div style="border-top:1px solid #ddd;padding:10px 0">',
        f'<div style="font-size:15px"><b>{esc(j["company"])}</b>: <a href="{esc(j["url"] or "")}">{esc(j["title"])}</a> {" ".join(tags)}</div>',
        f'<div style="color:#555;font-size:13px">{esc(j["location"] or "Location not listed")} | Pay: {esc(j["pay"] or c.get("pay") or "not listed")}'
        f' | First seen {_et(j["first_seen_at"])} | H-1B: {esc(j["h1b"])} | Fit <b>{c["fit_score"]}/10</b> ({esc(c["function"])})</div>',
        f'<div style="font-size:13px;color:#333">{esc(c.get("fit_reason", ""))}</div>',
    ]
    if a:
        base = bank.BASES.get(a["base"], a["base"])
        note = f' <i>({esc(a["base_note"])})</i>' if a.get("base_note") else ""
        lines.append(f'<div style="font-size:13px;margin-top:4px"><b>Resume:</b> {esc(base)}{note}. {esc(a.get("base_reason", ""))}</div>')
        if a.get("swaps"):
            lines.append('<div style="font-size:13px"><b>Edits:</b><ul style="margin:2px 0 2px 18px;padding:0">')
            for s in a["swaps"]:
                flag = f' <b style="color:#b00">UNVERIFIED: {esc(s["unverified_note"])}</b>' if s.get("unverified") else ""
                lines.append(f'<li>Swap {esc(s["remove_code"])} for {esc(s["add_code"])}: "{esc(s["add_text"])}" ({esc(s["why"])}){flag}</li>')
            lines.append("</ul></div>")
        else:
            lines.append('<div style="font-size:13px"><b>Edits:</b> use base as is</div>')
        if a.get("keywords"):
            lines.append(f'<div style="font-size:13px"><b>Check keywords:</b> {esc(", ".join(a["keywords"]))}</div>')
    if j["contacts"]:
        lines.append(f'<div style="font-size:13px"><b>Contacts:</b> {esc("; ".join(j["contacts"]))}</div>')
    lines.append("</div>")
    return "\n".join(lines)


def build(con, now: datetime | None = None, window_hours=24, title_date=None, extra_html="", include_backlog=False, max_roles=None):
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(hours=window_hours)
    roles = collect(con, since, include_backlog=include_backlog)
    h = health.summarize(con, (now - timedelta(hours=26)).isoformat())
    eligible = sorted([j for j in roles if j["cls"]["bucket"] != "probably_not"], key=sort_key)
    probably_not = sorted([j for j in roles if j["cls"]["bucket"] == "probably_not"], key=sort_key)
    counts = Counter(j["cls"]["function"] for j in eligible)
    total_eligible = len(eligible)
    if max_roles and len(eligible) > max_roles:
        eligible = eligible[:max_roles]
        probably_not = probably_not[:10]
    date_s = title_date or now.astimezone(ET).strftime("%b %-d, %Y")
    subject = f"{total_eligible} new roles | {date_s}"
    count_line = " | ".join(f"{f}: {counts.get(f, 0)}" for f in FUNC_ORDER)
    body = [
        '<div style="font-family:-apple-system,Segoe UI,Arial,sans-serif;max-width:760px">',
        f'<h2 style="margin:0 0 4px">{total_eligible} new Summer 2027 MBA roles</h2>',
        (f'<div style="font-size:13px;color:#666">Showing the top {len(eligible)}. Full list in the backlog sheet.</div>' if total_eligible > len(eligible) else ""),
        f'<div style="font-size:14px">{count_line}</div>',
        '<div style="font-size:12px;color:#666">Every role below is also in the attached CSV, including the probably-not-eligible list.</div>',
        f'<div style="font-size:13px;color:{"#1a7f37" if not (h["failed"] or h["zero"]) else "#b00"};margin:4px 0 10px">{html.escape(health.line(h))}</div>',
    ]
    if not eligible:
        body.append('<p style="font-size:14px">No new roles first seen in the last 24 hours. The health line above shows the radar ran.</p>')
    body += [_role_html(j) for j in eligible]
    late = [] if include_backlog else sorted([j for j in collect(con, since, late=True) if j["cls"]["bucket"] != "probably_not"],
                                             key=sort_key)
    if late:
        body.append(f'<h3 style="margin-top:20px">Already open, newly covered ({len(late)})</h3>'
                    '<div style="font-size:12px;color:#666">Open roles at companies the radar just started covering. '
                    'They were missed by the first backfill, so they are listed once here.</div>')
        body += [_role_html(j) for j in late]
    if probably_not:
        body.append(f'<h3 style="margin-top:20px;color:#666">Probably not eligible ({len(probably_not)})</h3>'
                    '<div style="font-size:12px;color:#666">Undergrad-only, CS degree required, or not a summer 2027 internship. Listed so nothing is dropped silently.</div><ul style="font-size:12px;color:#666">')
        for j in probably_not:
            c = j["cls"]
            why = ", ".join(x for x in [("undergrad only" if c["degree_level"] == "undergrad_only" else ""),
                                        ("CS degree required" if c["cs_degree_required"] else ""),
                                        ("not summer 2027" if c["is_summer_2027_internship"] == "no" else ""),
                                        ("grad window" if c["grad_window_ok"] == "no" else "")] if x)
            body.append(f'<li>{html.escape(j["company"])}: <a href="{html.escape(j["url"] or "")}">{html.escape(j["title"])}</a> ({why})</li>')
        body.append("</ul>")
    body.append(extra_html)
    yday = (now.astimezone(ET) - timedelta(days=1)).date().isoformat()
    body.append(f'<div style="font-size:11px;color:#999;margin-top:20px">job-radar. "New" means first seen by the radar in the last 24 hours, not the ATS posted date.'
                f'<br>{html.escape(usage.spend_line(con, yday))}</div></div>')
    text = f"{subject}\n{count_line}\n{health.line(h)}\n\n" + "\n".join(
        f"- {j['company']}: {j['title']} ({j['location'] or 'n/a'}) fit {j['cls']['fit_score']} {j['url']}" for j in eligible)
    if late:
        subject = subject.replace(" new roles |", f" new roles (+{len(late)} newly covered) |")
    return {"subject": subject, "html": "\n".join(body), "text": text, "n": total_eligible, "roles": eligible, "late": late,
            "probably_not": probably_not, "health": h}


def send(subject, html_body, text_body, to=EMAIL, attachments=()):
    if not GMAIL_APP_PASSWORD:
        raise RuntimeError("GMAIL_APP_PASSWORD not set")
    msg = MIMEMultipart("mixed")
    msg["Subject"], msg["From"], msg["To"] = subject, EMAIL, to
    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(text_body, "plain", "utf-8"))
    alt.attach(MIMEText(html_body, "html", "utf-8"))
    msg.attach(alt)
    for path in attachments:
        part = MIMEApplication(open(path, "rb").read(), Name=path.name)
        part["Content-Disposition"] = f'attachment; filename="{path.name}"'
        msg.attach(part)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context()) as s:
        s.login(EMAIL, GMAIL_APP_PASSWORD)
        s.sendmail(EMAIL, [to], msg.as_string())


def should_send(con, now: datetime | None = None, earliest_et_hour=3) -> tuple[bool, str]:
    """Send once per America/New_York calendar day, on the first run at or after 3am ET.
    Uses zoneinfo, so the EST/EDT switch (e.g. March 14, 2027) is handled without changing the cron."""
    now = now or datetime.now(timezone.utc)
    et = now.astimezone(ET)
    day = et.date().isoformat()
    if con.execute("SELECT 1 FROM digests WHERE et_date=? AND kind='daily'", (day,)).fetchone():
        return False, f"already sent for {day}"
    if et.hour < earliest_et_hour:
        return False, f"too early ({et:%H:%M} ET)"
    return True, day


def mark_late_sent(con, roles, day):
    """Late-backlog roles are shown once; after a real send they become ordinary backlog."""
    con.executemany("UPDATE jobs SET digested_on=?, backlog=1 WHERE job_key=?", [(day, j["job_key"]) for j in roles])
    con.execute("UPDATE jobs SET backlog=1 WHERE backlog=2 AND digested_on IS NULL AND classification IS NOT NULL"
                " AND json_extract(classification, '$.bucket')='probably_not'")
    con.commit()


def mark_sent(con, day, n, kind="daily"):
    con.execute("INSERT OR REPLACE INTO digests(et_date, sent_at, n_roles, kind) VALUES (?,?,?,?)",
                (day, datetime.now(timezone.utc).isoformat(), n, kind))
    con.commit()


def daily_csv(con, now: datetime, window_hours=24):
    """Every role in today's email (new, already-open-newly-covered, probably-not-eligible) as one CSV, untruncated."""
    from radar import backfill
    since = (now - timedelta(hours=window_hours)).astimezone(timezone.utc).isoformat()
    rs = backfill.rows(con, "backlog=0 AND first_seen_at >= ?", (since,), section="new")
    rs += backfill.rows(con, "backlog=2 AND digested_on IS NULL", section="already open, newly covered")
    day = now.astimezone(ET).date().isoformat()
    from radar.config import OUT
    return backfill.write_csv(rs, OUT / f"job_radar_{day}.csv"), len(rs)
