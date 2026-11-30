import hashlib
import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

from radar.config import WEST_COAST

_SUFFIXES = r"\b(inc|incorporated|llc|ltd|corp|corporation|co|company|plc|group|holdings|the|usa|us|na|technologies|technology)\b"
_TRACKING = {"utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "gh_src", "lever-source",
             "source", "ref", "refId", "trackingId", "trk", "src", "gh_jid_src"}


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def company_norm(name: str) -> str:
    s = _ascii(name).replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = re.sub(_SUFFIXES, " ", s)
    return re.sub(r"\s+", " ", s).strip()


def title_norm(title: str) -> str:
    s = _ascii(title)
    s = re.sub(r"\((?:remote|hybrid|onsite|on-site)\)", " ", s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def location_norm(loc: str | None) -> str:
    s = _ascii(loc or "")
    s = s.split(";")[0].split("|")[0]
    s = re.sub(r"\b(united states( of america)?|usa|us)\b", " ", s)
    parts = [re.sub(r"[^a-z ]+", " ", p).strip() for p in re.split(r"[,/]| - ", s)]
    parts = [p for p in parts if p]
    return parts[0] if parts else "unspecified"


def url_norm(url: str | None) -> str:
    if not url:
        return ""
    try:
        p = urlsplit(url.strip())
    except ValueError:
        return url.strip().lower()
    q = [(k, v) for k, v in parse_qsl(p.query) if k not in _TRACKING]
    return urlunsplit((p.scheme.lower() or "https", p.netloc.lower(), p.path.rstrip("/"), urlencode(q), ""))


def job_key(company: str, title: str, location: str | None) -> str:
    raw = f"{company_norm(company)}|{title_norm(title)}|{location_norm(location)}"
    return hashlib.sha1(raw.encode()).hexdigest()[:20]


def west_coast_rank(location: str | None) -> int:
    """0 = Bay Area / Seattle / LA / CA / WA, 1 = remote, 2 = elsewhere in US / unknown."""
    s = _ascii(location or "")
    if any(w in s for w in WEST_COAST):
        return 0
    if "remote" in s:
        return 1
    return 2


def make_job(*, company, title, location, url, source, tier, posted_at=None, description=None, pay=None,
             deadline=None, raw=None) -> dict:
    return {
        "job_key": job_key(company, title, location),
        "company": company.strip(),
        "company_norm": company_norm(company),
        "title": re.sub(r"\s+", " ", title).strip(),
        "location": (location or "").strip() or None,
        "url": url,
        "url_norm": url_norm(url),
        "source": source,
        "tier": tier,
        "posted_at": posted_at,
        "description": description,
        "pay": pay,
        "deadline": deadline,
        "raw": raw,
    }


def strip_html(html: str | None) -> str:
    if not html:
        return ""
    import html as _h
    s = _h.unescape(html)
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>|</p>|</li>|</div>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = _h.unescape(s)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", s)).strip()
