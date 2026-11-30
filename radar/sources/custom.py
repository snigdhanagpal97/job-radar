"""Tier 1 adapters for big-company career sites with their own public search endpoints.

Meta and Uber have no public JSON search that answers plain requests (Meta renders with
GraphQL, Uber returns 403). They are covered by Simplify and alert emails and listed in the
manual-check report. Playwright is not used by default: it adds minutes and these sites
treat headless browsers as bots.
"""
import html as _h
import json
import re

from radar.normalize import make_job, strip_html
from radar.prefilter import prefilter
from radar.sources.ats import SourceError, _check, _keep


async def amazon(http, co):
    out, seen = [], set()
    for q in ("MBA intern", "MBA internship", "intern product manager", "intern program manager",
              "intern product marketing", "intern operations", "intern strategy", "leadership development intern"):
        offset = 0
        while True:
            r = _check(await http.get("https://www.amazon.jobs/en/search.json",
                                      params={"base_query": q, "country": "USA", "result_limit": 100,
                                              "offset": offset, "sort": "recent"}), "amazon")
            d = r.json()
            for j in d.get("jobs", []):
                if j["id_icims"] in seen:
                    continue
                seen.add(j["id_icims"])
                desc = strip_html((j.get("description") or "") + "\n" + (j.get("basic_qualifications") or "") +
                                  "\n" + (j.get("preferred_qualifications") or ""))
                out.append(_keep(make_job(company="Amazon", title=j["title"], location=j.get("normalized_location") or j.get("location"),
                                          url="https://www.amazon.jobs" + j["job_path"], source="custom:amazon", tier=1,
                                          posted_at=j.get("posted_date"), description=desc)))
            offset += 100
            if offset >= min(d.get("hits", 0), 500):
                break
    return out


async def eightfold(http, co):
    """Microsoft and Netflix run Eightfold career sites. co['token'] = 'host|domain'."""
    host, domain = co["token"].split("|")
    out, seen = [], set()
    for q in ("MBA intern", "intern product", "intern marketing", "intern strategy", "intern operations", "internship"):
        start = 0
        while True:
            r = _check(await http.get(f"https://{host}/api/pcsx/search",
                                      params={"domain": domain, "query": q, "location": "United States",
                                              "start": start, "num": 50}), co["name"])
            data = (r.json() or {}).get("data") or {}
            pos = data.get("positions") or []
            for p in pos:
                if p.get("id") in seen:
                    continue
                seen.add(p.get("id"))
                locs = p.get("standardizedLocations") or p.get("locations") or []
                url = p.get("positionUrl") or f"/careers/job/{p.get('id')}"
                out.append(_keep(make_job(company=co["name"], title=p.get("name", ""), location="; ".join(locs[:3]),
                                          url=url if url.startswith("http") else f"https://{host}{url}",
                                          source=f"custom:{co['name'].lower()}", tier=1,
                                          posted_at=str(p.get("postedTs") or ""))))
            start += 50
            if not pos or start >= min(data.get("count", 0), 300):
                break
    return out


async def tiktok(http, co):
    out, seen = [], set()
    for q in ("MBA", "intern product", "intern marketing", "intern strategy", "intern operations", "2027 summer"):
        offset = 0
        while True:
            r = _check(await http.post("https://api.lifeattiktok.com/api/v1/public/supplier/search/job/posts",
                                       json={"keyword": q, "limit": 50, "offset": offset, "recruitment_id_list": [],
                                             "job_category_id_list": [], "location_code_list": [], "subject_id_list": []},
                                       headers={"website-path": "tiktok"}), "tiktok")
            d = (r.json() or {}).get("data") or {}
            posts = d.get("job_post_list") or []
            for j in posts:
                if j["id"] in seen:
                    continue
                seen.add(j["id"])
                city = (j.get("city_info") or {})
                loc = city.get("en_name") or ""
                parent = (city.get("parent") or {}).get("en_name")
                country = ((city.get("parent") or {}).get("parent") or {}).get("en_name")
                loc = ", ".join(x for x in (loc, parent, country) if x)
                desc = (j.get("description") or "") + "\n" + (j.get("requirement") or "")
                out.append(_keep(make_job(company="TikTok", title=j["title"], location=loc,
                                          url=f"https://lifeattiktok.com/search/{j['id']}", source="custom:tiktok", tier=1,
                                          description=desc)))
            offset += 50
            if not posts or offset >= min(d.get("count", 0), 400):
                break
    # TikTok lists global roles; keep US only.
    return [j for j in out if re.search(r"united states|, (ca|wa|ny|tx|il)\b|usa", (j["location"] or "").lower())]


async def google(http, co):
    out, seen = [], set()
    for q in ('"MBA Intern"', '"MBA" intern', '"MBA" 2027', '"product manager" intern', '"product marketing" intern'):
        for page in range(1, 8):
            r = _check(await http.get("https://www.google.com/about/careers/applications/jobs/results/",
                                      params={"q": q, "page": page},
                                      headers={"Accept": "text/html"}), "google")
            cards = r.text.split('<h3 class="QJPWVe">')[1:]
            new = 0
            for c in cards:
                title = _h.unescape(c.split("</h3>")[0])
                m = re.search(r'href="(jobs/results/(\d+)-[^"?]+)', c)
                if not m or m.group(2) in seen:
                    continue
                seen.add(m.group(2))
                new += 1
                locs = [_h.unescape(x) for x in re.findall(r'class="r0wTof ">([^<]+)<', c)]
                quals = strip_html(c.split("Minimum qualifications", 1)[1][:1500]) if "Minimum qualifications" in c else ""
                company = re.search(r"corporate_fare</i><span>([^<]+)<", c)
                out.append(_keep(make_job(company=_h.unescape(company.group(1)) if company else "Google", title=title,
                                          location="; ".join(dict.fromkeys(locs)),
                                          url="https://www.google.com/about/careers/applications/" + m.group(1),
                                          source="custom:google", tier=1, description=quals)))
            if not new:
                break
    # Search is global; keep roles with at least one US location (or none listed).
    return [j for j in out if not j["location"] or "USA" in j["location"] or "United States" in j["location"]]


async def apple(http, co):
    out, seen = [], set()
    for q, extra in (("", "&team=internships-STDNT-INTRN"), ("MBA", ""), ("MBA intern", "")):
        for page in range(1, 15):
            url = f"https://jobs.apple.com/en-us/search?location=united-states-USA&page={page}{extra}"
            if q:
                url += f"&search={q.replace(' ', '%20')}"
            r = _check(await http.get(url, headers={"Accept": "text/html"}), "apple")
            m = re.search(r'__staticRouterHydrationData = JSON.parse\((".*?")\);', r.text, re.S)
            if not m:
                raise SourceError("apple: page format changed")
            data = json.loads(json.loads(m.group(1)))
            res = ((data.get("loaderData") or {}).get("search") or {}).get("searchResults") or []
            new = 0
            for j in res:
                pid = j.get("positionId") or j.get("id")
                if pid in seen:
                    continue
                seen.add(pid)
                new += 1
                locs = [l.get("name") for l in j.get("locations") or [] if l.get("name")]
                slug = j.get("transformedPostingTitle") or ""
                out.append(_keep(make_job(company="Apple", title=j.get("postingTitle", ""), location="; ".join(locs),
                                          url=f"https://jobs.apple.com/en-us/details/{pid}/{slug}",
                                          source="custom:apple", tier=1, posted_at=j.get("postDateInGMT"),
                                          description=j.get("jobSummary"))))
            if not new or not q and page > 12:
                break
            if q and page >= 3:
                break
    return out


ADAPTERS = {"amazon": amazon, "eightfold": eightfold, "tiktok": tiktok, "google": google, "apple": apple}
