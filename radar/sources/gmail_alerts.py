"""Tier 2: job-alert emails in Gmail (LinkedIn, Simplify, Handshake, Indeed, Glassdoor), read over IMAP.

Reads only alert senders, only the last few days, read-only (BODY.PEEK so nothing is marked read).
Never logs into or scrapes LinkedIn itself.
"""
import email
import imaplib
import re
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from html.parser import HTMLParser

from radar.config import EMAIL, GMAIL_APP_PASSWORD
from radar.normalize import make_job, strip_html
from radar.sources.ats import SourceError, _keep

SENDERS = {
    "linkedin": ["jobalerts-noreply@linkedin.com", "jobs-noreply@linkedin.com", "jobs-listings@linkedin.com"],
    "simplify": ["simplify.jobs"],
    "handshake": ["joinhandshake.com"],
    "indeed": ["alert@indeed.com", "indeed.com"],
    "glassdoor": ["glassdoor.com"],
}
JOB_LINK = re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(\d+)|simplify\.jobs/p/|joinhandshake\.com/(?:.*?)jobs/(\d+)|"
                      r"indeed\.com/(?:rc/clk|viewjob|pagead)|glassdoor\.com/.*?(?:job-listing|partner/jobListing)", re.I)


class _Links(HTMLParser):
    """Collects (href, anchor text, following text) for each link."""

    def __init__(self):
        super().__init__()
        self.items, self._href, self._buf, self._after = [], None, [], []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._buf = []

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.items.append([self._href, " ".join(self._buf).strip(), []])
            self._href = None

    def handle_data(self, data):
        d = data.strip()
        if not d:
            return
        if self._href is not None:
            self._buf.append(d)
        elif self.items and len(self.items[-1][2]) < 6:
            self.items[-1][2].append(d)


def parse_alert(html: str, provider: str):
    p = _Links()
    p.feed(html)
    out, seen = [], set()
    for href, text, after in p.items:
        if not href or not JOB_LINK.search(href) or len(text) < 4 or text.lower() in ("view job", "apply", "see all jobs"):
            continue
        m = re.search(r"jobs/view/(\d+)", href)
        url = f"https://www.linkedin.com/jobs/view/{m.group(1)}" if m else href.split("?")[0] if provider != "indeed" else href
        if url in seen:
            continue
        seen.add(url)
        lines = [a for a in after if a not in ("·", "|", "-")]
        company = lines[0] if lines else "Unknown"
        location = lines[1] if len(lines) > 1 else None
        if " · " in company:
            company, _, location = company.partition(" · ")
        out.append((text, company, location, url))
    return out


def fetch(days: int = 3):
    if not GMAIL_APP_PASSWORD:
        raise SourceError("gmail: GMAIL_APP_PASSWORD not set")
    M = imaplib.IMAP4_SSL("imap.gmail.com")
    try:
        M.login(EMAIL, GMAIL_APP_PASSWORD)
        M.select('"[Gmail]/All Mail"', readonly=True)
        since = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")
        jobs = []
        for provider, senders in SENDERS.items():
            for s in senders:
                typ, data = M.search(None, f'(SINCE {since} FROM "{s}")')
                for num in (data[0].split() if typ == "OK" else [])[-60:]:
                    typ, msg_data = M.fetch(num, "(BODY.PEEK[])")
                    if typ != "OK":
                        continue
                    msg = email.message_from_bytes(msg_data[0][1])
                    subject = str(make_header(decode_header(msg.get("Subject", ""))))
                    html = None
                    for part in msg.walk():
                        if part.get_content_type() == "text/html":
                            html = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                            break
                    if not html:
                        continue
                    for title, company, location, url in parse_alert(html, provider):
                        job = make_job(company=company, title=title, location=location, url=url,
                                       source=f"alert:{provider}", tier=2, raw={"subject": subject})
                        _keep(job)
                        if not job["prefilter"] and re.search(r"intern", title, re.I):
                            job["prefilter"], job["prefilter_reason"] = 1, "alert-intern"
                        job["low_confidence_parse"] = True
                        jobs.append(job)
        return jobs
    finally:
        try:
            M.logout()
        except Exception:
            pass
