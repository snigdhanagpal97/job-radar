"""Tier 2: SimplifyJobs Summer 2027 internships listings (machine-readable)."""
from datetime import datetime, timezone

from radar.normalize import make_job
from radar.sources.ats import _check, _keep

URL = "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json"
KEEP_CATEGORIES = {"product", "product management", "business", "marketing", "strategy", "operations", "other"}


async def fetch(http):
    r = _check(await http.get(URL), "simplify")
    out = []
    for j in r.json():
        if not j.get("active") or not j.get("is_visible", True):
            continue
        if not any("2027" in t for t in j.get("terms") or []):
            continue
        cat = (j.get("category") or "").lower()
        for loc in (j.get("locations") or [""])[:1] or [""]:
            job = make_job(company=j["company_name"], title=j["title"], location="; ".join(j.get("locations") or []) or loc,
                           url=j.get("url"), source="simplify", tier=2,
                           posted_at=datetime.fromtimestamp(j.get("date_posted", 0), timezone.utc).isoformat(),
                           raw={"sponsorship": j.get("sponsorship"), "degrees": j.get("degrees"), "category": j.get("category")})
            _keep(job)
            if cat in KEEP_CATEGORIES and not job["prefilter"] and "intern" in j["title"].lower():
                job["prefilter"], job["prefilter_reason"] = 1, "simplify-category"
            out.append(job)
    return out
