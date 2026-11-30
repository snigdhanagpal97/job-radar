"""Tier 1 adapters for standard ATS APIs. Each returns a list of normalized job dicts.

Adapters fetch the full board (or an intern search where the API supports it), apply the
broad pre-filter, and fetch full descriptions only for jobs that pass.
"""
import asyncio
import json
import re

from radar.normalize import make_job, strip_html
from radar.prefilter import prefilter


class SourceError(Exception):
    pass


def _check(r, what):
    if r.status_code != 200:
        raise SourceError(f"{what}: HTTP {r.status_code}")
    return r


def _keep(job):
    ok, why = prefilter(job["title"], job.get("description"))
    job["prefilter"] = 1 if ok else 0
    job["prefilter_reason"] = why
    return job


# ---------- Greenhouse ----------
async def greenhouse(http, co):
    token = co["token"]
    r = _check(await http.get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"), "greenhouse")
    out = []
    for j in r.json().get("jobs", []):
        desc = strip_html(j.get("content"))
        pay = None
        m = re.search(r"\$\s?\d[\d,]*(?:\.\d+)?\s*(?:-|–|to)\s*\$?\s?\d[\d,]*(?:\.\d+)?(?:\s*(?:/|per)\s*(?:hour|hr|year|yr|week|month))?", desc)
        if m:
            pay = m.group(0)
        loc = (j.get("location") or {}).get("name") or ""
        if re.fullmatch(r"(?i)\s*(in[- ]office|hybrid|remote|on[- ]?site|multiple locations?)\s*", loc or " "):
            m2 = re.search(r" - ([A-Z][\w .]+, [A-Z]{2,})\s*$", j["title"])
            loc = m2.group(1) if m2 else loc
        out.append(_keep(make_job(company=co["name"], title=j["title"], location=loc,
                                  url=j.get("absolute_url"), source=f"greenhouse:{token}", tier=1,
                                  posted_at=j.get("first_published") or j.get("updated_at"), description=desc, pay=pay)))
    return out


# ---------- Lever ----------
async def lever(http, co):
    token = co["token"]
    r = _check(await http.get(f"https://api.lever.co/v0/postings/{token}?mode=json"), "lever")
    out = []
    for j in r.json():
        cats = j.get("categories") or {}
        sal = j.get("salaryRange") or {}
        pay = f"${sal.get('min'):,}-${sal.get('max'):,} {sal.get('interval','')}".strip() if sal.get("min") else None
        desc = (j.get("descriptionPlain") or "") + "\n" + "\n".join(
            f"{l.get('text')}: {strip_html(l.get('content'))}" for l in j.get("lists") or [])
        out.append(_keep(make_job(company=co["name"], title=j["text"], location=cats.get("location"),
                                  url=j.get("hostedUrl"), source=f"lever:{token}", tier=1,
                                  posted_at=str(j.get("createdAt")), description=desc, pay=pay)))
    return out


# ---------- Ashby ----------
async def ashby(http, co):
    token = co["token"]
    r = _check(await http.get(f"https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true"), "ashby")
    out = []
    for j in r.json().get("jobs", []):
        if j.get("isListed") is False:
            continue
        comp = (j.get("compensation") or {}).get("compensationTierSummary")
        out.append(_keep(make_job(company=co["name"], title=j["title"], location=j.get("location"),
                                  url=j.get("jobUrl"), source=f"ashby:{token}", tier=1, posted_at=j.get("publishedAt"),
                                  description=j.get("descriptionPlain") or strip_html(j.get("descriptionHtml")),
                                  pay=comp)))
    return out


# ---------- SmartRecruiters ----------
async def smartrecruiters(http, co):
    token = co["token"]
    base = f"https://api.smartrecruiters.com/v1/companies/{token}/postings"
    seen, rows = set(), []
    for q in ("intern", "mba", "summer"):
        offset = 0
        while True:
            r = _check(await http.get(base, params={"q": q, "limit": 100, "offset": offset}), "smartrecruiters")
            d = r.json()
            for j in d.get("content", []):
                if j["id"] not in seen:
                    seen.add(j["id"])
                    rows.append(j)
            offset += 100
            if offset >= d.get("totalFound", 0) or offset >= 1000:
                break
    out = []
    for j in rows:
        loc = j.get("location") or {}
        loc_s = loc.get("fullLocation") or ", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x)
        job = _keep(make_job(company=co["name"], title=j["name"], location=loc_s,
                             url=f"https://jobs.smartrecruiters.com/{token}/{j['id']}", source=f"smartrecruiters:{token}",
                             tier=1, posted_at=j.get("releasedDate")))
        out.append(job)
    await _fill(out, lambda j: _sr_detail(http, base, j))
    return out


async def _sr_detail(http, base, job):
    jid = job["url"].rsplit("/", 1)[1]
    r = await http.get(f"{base}/{jid}")
    if r.status_code == 200:
        sec = (r.json().get("jobAd") or {}).get("sections") or {}
        job["description"] = "\n".join(strip_html((sec.get(k) or {}).get("text")) for k in
                                       ("companyDescription", "jobDescription", "qualifications", "additionalInformation"))


# ---------- Workable ----------
async def workable(http, co):
    token = co["token"]
    r = _check(await http.get(f"https://apply.workable.com/api/v1/widget/accounts/{token}?details=true"), "workable")
    out = []
    for j in r.json().get("jobs", []):
        loc = ", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x)
        out.append(_keep(make_job(company=co["name"], title=j["title"], location=loc, url=j.get("url") or j.get("shortlink"),
                                  source=f"workable:{token}", tier=1, posted_at=j.get("published_on"),
                                  description=strip_html(j.get("description")))))
    return out


# ---------- Workday ----------
WD_QUERIES = (("MBA", 1),)  # (search text, max pages of 20): one request; "intern" alone returns mostly non-intern roles


async def workday(http, co):
    """co['token'] = 'host/tenant/site', e.g. 'salesforce.wd12.myworkdayjobs.com/salesforce/External_Career_Site'.
    Optional co['_queries'] overrides WD_QUERIES; co['_known'] is a set of url_norms we already have, whose
    details are not fetched again (keeps the request count low)."""
    from radar.normalize import url_norm
    host, tenant, site = co["token"].split("/")
    api = f"https://{host}/wday/cxs/{tenant}/{site}"
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    queries = co.get("_queries") or WD_QUERIES
    known = co.get("_known") or set()
    rows, errors = {}, []
    for q, max_pages in queries:
        offset, total = 0, None
        while True:
            r = await http.post(f"{api}/jobs", json={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": q},
                                headers=headers)
            if r.status_code in (400, 422):  # some tenants reject a query string; try the others
                errors.append(f"{q!r}: HTTP {r.status_code}")
                break
            _check(r, "workday")
            d = r.json()
            if total is None:
                total = d.get("total", 0)
            for j in d.get("jobPostings", []):
                rows.setdefault(j.get("externalPath"), j)
            offset += 20
            if offset >= total or offset >= 20 * max_pages or not d.get("jobPostings"):
                break
    if len(errors) == len(queries):
        raise SourceError("workday: every query rejected (" + "; ".join(errors) + ")")
    out = []
    for path, j in rows.items():
        if not path:
            continue
        job = _keep(make_job(company=co["name"], title=j.get("title", ""), location=j.get("locationsText"),
                             url=f"https://{host}/en-US/{site}{path}", source=f"workday:{tenant}", tier=1,
                             posted_at=j.get("postedOn")))
        if job["url_norm"] not in known:
            job["_wd_path"] = f"{api}{path}"
        out.append(job)
    await _fill(out, lambda jb: _wd_detail(http, jb))
    return out


async def _wd_detail(http, job):
    path = job.pop("_wd_path", None)
    if not path:
        return
    r = await http.get(path, headers={"Accept": "application/json"})
    if r.status_code == 200:
        info = r.json().get("jobPostingInfo") or {}
        job["description"] = strip_html(info.get("jobDescription"))
        locs = [info.get("location")] + (info.get("additionalLocations") or [])
        job["location"] = "; ".join(l for l in locs if l) or job["location"]
        if info.get("startDate"):
            job["posted_at"] = info["startDate"]


async def _fill(jobs, fn, limit=60):
    """Fetch details only for jobs that passed the pre-filter (capped)."""
    todo = [j for j in jobs if j.get("prefilter") and ("_wd_path" in j or not any(k.startswith("_wd") for k in j))][:limit]
    await asyncio.gather(*(fn(j) for j in todo), return_exceptions=True)
    for j in todo:  # re-run prefilter now that we have descriptions
        _keep(j)
    for j in jobs:
        j.pop("_wd_path", None)


ADAPTERS = {
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "smartrecruiters": smartrecruiters,
    "workable": workable,
    "workday": workday,
}


# ---------- Oracle Recruiting Cloud (common at large non-tech companies) ----------
async def oracle(http, co):
    """co['token'] = 'host|siteNumber', e.g. 'xxxx.fa.us2.oraclecloud.com|CX_1'."""
    host, site = co["token"].split("|")
    out, seen = [], set()
    for q in ("intern", "internship", "MBA"):
        url = (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
               f"&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber={site},facetsList=NONE,"
               f"limit=200,keyword=%22{q}%22,sortBy=POSTING_DATES_DESC")
        r = _check(await http.get(url), "oracle")
        for item in r.json().get("items", []):
            for j in item.get("requisitionList", []):
                if j["Id"] in seen:
                    continue
                seen.add(j["Id"])
                out.append(_keep(make_job(company=co["name"], title=j.get("Title", ""), location=j.get("PrimaryLocation"),
                                          url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{j['Id']}",
                                          source=f"oracle:{host.split('.')[0]}", tier=1, posted_at=j.get("PostedDate"),
                                          description=j.get("ShortDescriptionStr"))))
    return out


ADAPTERS["oracle"] = oracle


# ---------- Careers-site sitemaps (sitemaps are published for crawlers; robots.txt lists them) ----------
# Job-URL shapes of common careers platforms. Each has a `slug` group (title words); some have `loc`.
SITEMAP_PATTERNS = {
    "radancy": r"/job/(?P<loc>[^/]+)/(?P<slug>[^/]+)/\d+/\d+/?$",           # TalentBrew: /job/{city}/{title}/{org}/{id}
    "phenom": r"/job/(?P<id>[A-Za-z]*-?\d[\w-]*)/(?P<slug>[^/?#]+)/?$",       # Phenom: /job/{REQ id}/{Title-Slug}
    "target": r"/jobs/[^/]+/[^/]+/(?P<slug>[^/?#]+)/?$",
}


def _sitemap_locs(text):
    return re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", text)


def _prefer_english(urls):
    """US English first, then global English, then any English, then whatever exists."""
    def rank(u):
        u = u.lower()
        return (0 if re.search(r"/us/en/|/en-us/|/en_us/", u) else 1 if "/global/en/" in u
                else 2 if re.search(r"/en/", u) else 3 if "jobsitemap" in u or "sitemap_index" in u else 4)
    return sorted(urls, key=rank)[:6]


async def sitemap(http, co):
    """co['token'] = 'sitemap_url|regex' (regex may also be a SITEMAP_PATTERNS key). Follows one level of sitemap
    index, English sitemaps first. Titles come from URL slugs, so these jobs classify as low confidence."""
    url, pattern = co["token"].split("|", 1)
    rx = re.compile(SITEMAP_PATTERNS.get(pattern, pattern))
    r = _check(await http.get(url, headers={"Accept": "application/xml,text/xml"}), "sitemap")
    locs = _sitemap_locs(r.text)
    children = [u for u in locs if u.endswith(".xml")]
    if children:
        locs = [u for u in locs if not u.endswith(".xml")]
        for child in _prefer_english(children):
            cr = await http.get(child, headers={"Accept": "application/xml,text/xml"})
            if cr.status_code == 200:
                locs += _sitemap_locs(cr.text)
    out, seen = [], set()
    for loc_url in locs:
        m = rx.search(loc_url)
        if not m:
            continue
        slug = re.sub(r"%2c|,", ",", m.group("slug"), flags=re.I)
        title = re.sub(r"[-_]+", " ", slug).replace(" ,", ",").strip()
        key = title.lower()
        if key in seen:  # same job listed under several locales
            continue
        seen.add(key)
        loc = m.groupdict().get("loc")
        if loc:
            loc = re.sub(r"[-_]+", " ", loc).title()
        else:
            lm = re.search(r"([a-z]+), ([a-z]{2})\b", title, re.I) or re.search(r"\b([A-Z][a-z]+) ([A-Z]{2})$", title)
            loc = f"{lm.group(1).strip().title()}, {lm.group(2).upper()}" if lm else None
        if not loc:  # slug-only titles often end with the country ("... Intern United States", "... Singapore")
            from radar.geo import FOREIGN
            fm = FOREIGN.search(title)
            loc = fm.group(0).title() if fm else ("United States" if re.search(r"(?i)united states|\busa\b", title) else None)
        out.append(_keep(make_job(company=co["name"], title=title if title != title.lower() else title.title(),
                                  location=loc, url=loc_url, source=f"sitemap:{co['name'].lower()}", tier=1)))
    return out


ADAPTERS["sitemap"] = sitemap
