"""Build radar/universe/companies.yaml from seed.txt: dedupe, verify hints, auto-detect each company's ATS.

    python -m radar detect            # full rebuild (slow: thousands of polite requests)
    python -m radar detect --only X   # one company

Workday is probed with the same polite client; when Workday rate-limits the machine, those
companies are kept as `status: unverified` and verified on the next run instead of being dropped.
"""
import asyncio
import re
from pathlib import Path

import yaml

from radar.config import UNIVERSE
from radar.http import Polite
from radar.normalize import company_norm

SEED = Path(__file__).with_name("seed.txt")
HINT_ATS = {"gh": "greenhouse", "lever": "lever", "ashby": "ashby", "sr": "smartrecruiters", "workable": "workable",
            "wd": "workday", "oracle": "oracle", "custom": None, "eightfold": "eightfold"}

LINK_PATTERNS = [
    ("workday", re.compile(r"https?://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)")),
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([a-z0-9_-]+)", re.I)),
    ("lever", re.compile(r"jobs\.lever\.co/([a-z0-9_-]+)", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([a-z0-9_.-]+)", re.I)),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_-]+)")),
    ("workable", re.compile(r"apply\.workable\.com/([a-z0-9_-]+)", re.I)),
    ("oracle", re.compile(r"https?://([a-z0-9-]+\.fa(?:\.[a-z0-9]+)?\.oraclecloud\.com)/hcmUI/CandidateExperience/[a-z]{2}/sites/([A-Za-z0-9_]+)")),
    ("icims", re.compile(r"([a-z0-9-]+)\.icims\.com", re.I)),
    ("successfactors", re.compile(r"(career\d*\.successfactors\.(?:com|eu))|jobs\.sap\.com", re.I)),
    ("taleo", re.compile(r"([a-z0-9-]+)\.taleo\.net", re.I)),
    ("phenom", re.compile(r"cdn\.phenompeople\.com|phenom", re.I)),
    ("eightfold", re.compile(r"([a-z0-9.-]+)\.eightfold\.ai", re.I)),
    ("jobvite", re.compile(r"jobs\.jobvite\.com/([a-z0-9_-]+)", re.I)),
    ("avature", re.compile(r"([a-z0-9-]+)\.avature\.net", re.I)),
]
SUPPORTED = {"greenhouse", "lever", "ashby", "smartrecruiters", "workable", "workday", "oracle", "amazon", "eightfold",
             "google", "apple", "tiktok"}


def parse_seed(path=SEED):
    by_domain, order = {}, []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")] + ["", "", ""]
        name, industry, domain, hint, tags = parts[:5]
        tags = [t.strip() for t in tags.split(",") if t.strip()]
        key = domain.lower() or company_norm(name)
        if key in by_domain:  # same company listed twice (brands, tech arms): merge tags
            by_domain[key]["tags"] = sorted(set(by_domain[key]["tags"]) | set(tags))
            continue
        by_domain[key] = {"name": name, "industry": industry, "domain": domain.lower(), "hint": hint, "tags": tags}
        order.append(key)
    return [by_domain[k] for k in order]


def slugs(co):
    n = re.sub(r"[^a-z0-9 &-]", "", co["name"].lower()).replace("&", "and")
    words = [w for w in re.split(r"[\s-]+", n) if w]
    stem = co["domain"].split(".")[0] if co["domain"] else ""
    cands = ["".join(words), "-".join(words), stem, words[0] if words else "", "".join(words) + "inc"]
    return [c for c in dict.fromkeys(cands) if c and len(c) > 1]


def _name_ok(found: str, co) -> bool:
    """A guessed slug only counts if the board's own company name matches ours."""
    a, b = company_norm(found or ""), company_norm(co["name"])
    stem = (co.get("domain") or "").split(".")[0]
    return bool(a) and (a == b or a.startswith(b + " ") or b.startswith(a + " ") or a.replace(" ", "") == stem)


async def _board_name(http, ats, token):
    try:
        if ats == "greenhouse":
            r = await http.get(f"https://boards-api.greenhouse.io/v1/boards/{token}", tries=2)
            return r.json().get("name") if r.status_code == 200 else None
        if ats == "workable":
            r = await http.get(f"https://apply.workable.com/api/v1/widget/accounts/{token}", tries=2)
            d = r.json() if r.status_code == 200 else {}
            return d.get("name") if d.get("jobs") else None
        if ats == "ashby":
            r = await http.get(f"https://api.ashbyhq.com/posting-api/job-board/{token}", tries=2)
            d = r.json() if r.status_code == 200 else {}
            return (d.get("jobs") or [{}])[0].get("companyName") or token if d.get("jobs") is not None else None
        if ats == "lever":
            r = await http.get(f"https://api.lever.co/v0/postings/{token}?mode=json&limit=1", tries=2)
            return token if r.status_code == 200 and r.json() else None
        if ats == "smartrecruiters":
            r = await http.get(f"https://api.smartrecruiters.com/v1/companies/{token}/postings?limit=1", tries=2)
            d = r.json() if r.status_code == 200 else {}
            return ((d.get("content") or [{}])[0].get("company") or {}).get("name") if d.get("totalFound", 0) >= 3 else None
    except Exception:
        return None


async def _probe(http, ats, token):
    try:
        if ats == "greenhouse":
            r = await http.get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs", tries=2)
            return r.status_code == 200 and "jobs" in r.json()
        if ats == "lever":
            r = await http.get(f"https://api.lever.co/v0/postings/{token}?mode=json&limit=1", tries=2)
            return r.status_code == 200 and isinstance(r.json(), list)
        if ats == "ashby":
            r = await http.get(f"https://api.ashbyhq.com/posting-api/job-board/{token}", tries=2)
            return r.status_code == 200 and "jobs" in r.json()
        if ats == "smartrecruiters":
            r = await http.get(f"https://api.smartrecruiters.com/v1/companies/{token}/postings?limit=1", tries=2)
            return r.status_code == 200 and r.json().get("totalFound", 0) > 0
        if ats == "workable":
            r = await http.get(f"https://apply.workable.com/api/v1/widget/accounts/{token}", tries=2)
            return r.status_code == 200 and "jobs" in r.json()
        if ats == "workday":
            host, tenant, site = token.split("/")
            r = await http.post(f"https://{host}/wday/cxs/{tenant}/{site}/jobs", tries=2,
                                json={"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""},
                                headers={"Content-Type": "application/json", "Accept": "application/json"})
            if r.status_code == 429:
                return None  # rate limited: unknown, not wrong
            return r.status_code == 200 and "total" in r.json()
        if ats == "oracle":
            host, site = token.split("|")
            r = await http.get(f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
                               f"&finder=findReqs;siteNumber={site},limit=1", tries=2)
            return r.status_code == 200 and "items" in r.json()
    except Exception:
        return False
    return None


async def _scan_careers(http, co):
    if not co["domain"]:
        return None, None, None
    d = co["domain"]
    urls = [f"https://careers.{d}", f"https://www.{d}/careers", f"https://jobs.{d}", f"https://{d}/careers"]
    for u in urls:
        try:
            r = await http.get(u, tries=1, headers={"Accept": "text/html"})
        except Exception:
            continue
        if r.status_code != 200:
            continue
        text = str(r.url) + "\n" + r.text[:600000]
        for ats, pat in LINK_PATTERNS:
            m = pat.search(text)
            if not m:
                continue
            if ats == "workday":
                return ats, f"{m.group(1)}.{m.group(2)}.myworkdayjobs.com/{m.group(1)}/{m.group(3)}", str(r.url)
            if ats == "oracle":
                return ats, f"{m.group(1)}|{m.group(2)}", str(r.url)
            if ats in ("greenhouse", "lever", "ashby", "smartrecruiters", "workable", "jobvite"):
                return ats, m.group(1), str(r.url)
            return ats, m.group(1) if m.groups() and m.group(1) else "", str(r.url)
        return "unknown", "", str(r.url)
    return None, None, None


async def detect_one(http, co):
    out = {k: co[k] for k in ("name", "industry", "domain", "tags")}
    hint = co.get("hint") or ""
    if hint:
        kind, _, token = hint.partition(":")
        token = token.replace("#", "|")
        if kind == "none":
            out.update(ats=None, token=None, status=f"unsupported:{token}", how="hint")
            return out
        if kind == "custom":
            out.update(ats=token, token=token, status="ok", how="hint")
            return out
        ats = HINT_ATS.get(kind)
        if ats == "eightfold":
            out.update(ats=ats, token=token, status="ok", how="hint")
            return out
        ok = await _probe(http, ats, token)
        if ok or ok is None:
            out.update(ats=ats, token=token, status="ok" if ok else "unverified", how="hint")
            return out
    for ats in ("greenhouse", "lever", "ashby", "workable", "smartrecruiters"):
        for s in slugs(co):
            if ats == "smartrecruiters":
                s = co["name"].replace(" ", "").replace("&", "")
            name = await _board_name(http, ats, s)
            if name and (_name_ok(name, co) or (ats in ("lever", "ashby") and len(s) > 5 and s == slugs(co)[0])):
                out.update(ats=ats, token=s, status="ok", how="slug", board_name=name)
                return out
            if ats == "smartrecruiters":
                break
    ats, token, url = await _scan_careers(http, co)
    out["careers_url"] = url
    if ats in ("workday", "oracle", "greenhouse", "lever", "ashby", "smartrecruiters", "workable"):
        ok = await _probe(http, ats, token)
        out.update(ats=ats, token=token, status="ok" if ok else "unverified", how="careers-page")
    elif ats == "eightfold" and token:
        out.update(ats=ats, token=f"{token}.eightfold.ai|{co['domain']}", status="unverified", how="careers-page")
    elif ats:
        out.update(ats=ats, token=token, status=f"unsupported:{ats}", how="careers-page")
    else:
        out.update(ats=None, token=None, status="not_found", how="none")
    if hint and out["status"] not in ("ok",):
        out["bad_hint"] = hint
    return out


async def build_async(only=None, existing=None):
    seed = parse_seed()
    if only:
        seed = [c for c in seed if c["name"] in only]
    http = Polite(per_host=3, spacing=0.35, timeout=20)
    try:
        sem = asyncio.Semaphore(25)

        async def run(c):
            async with sem:
                return await detect_one(http, c)
        results = await asyncio.gather(*(run(c) for c in seed))
    finally:
        await http.aclose()
    if existing and only:
        keep = [c for c in existing if c["name"] not in only]
        results = keep + list(results)
    return results


def write(companies, path=UNIVERSE):
    from collections import Counter
    stats = Counter(c["status"].split(":")[0] for c in companies)
    header = ("# Generated by `python -m radar detect` from seed.txt. Safe to hand-edit `ats`/`token`/`status`.\n"
              f"# {len(companies)} companies; status counts: {dict(stats)}\n")
    with open(path, "w") as f:
        f.write(header)
        yaml.safe_dump({"companies": companies}, f, sort_keys=False, allow_unicode=True, width=200)


def run(only=None):
    existing = None
    if only and UNIVERSE.exists():
        existing = yaml.safe_load(UNIVERSE.read_text())["companies"]
    res = asyncio.run(build_async(only, existing))
    write(res)
    return res


# ---------- Sitemap detection for companies without a working API ----------
async def _detect_sitemap(http, co):
    """Find a careers sitemap via robots.txt whose job URLs match a known careers-platform pattern."""
    import re as _re
    from radar.sources.ats import SITEMAP_PATTERNS, _prefer_english, _sitemap_locs
    d = co.get("domain") or ""
    hosts = [f"careers.{d}", f"jobs.{d}", f"www.{d}"]
    if co.get("careers_url"):
        from urllib.parse import urlsplit
        hosts.insert(0, urlsplit(co["careers_url"]).netloc)
    for h in dict.fromkeys(hosts):
        try:
            r = await http.get(f"https://{h}/robots.txt", tries=1, headers={"Accept": "text/plain"})
        except Exception:
            continue
        if r.status_code != 200:
            continue
        sms = _re.findall(r"(?im)^sitemap:\s*(\S+)", r.text)
        for sm in _prefer_english(sms)[:4]:
            try:
                sr = await http.get(sm, tries=1, headers={"Accept": "application/xml,text/xml"})
            except Exception:
                continue
            if sr.status_code != 200:
                continue
            locs = _sitemap_locs(sr.text)
            kids = [u for u in locs if u.endswith(".xml")]
            if kids:
                try:
                    kr = await http.get(_prefer_english(kids)[0], tries=1)
                    locs += _sitemap_locs(kr.text) if kr.status_code == 200 else []
                except Exception:
                    pass
            if "myworkdayjobs.com" in sm:
                continue  # Workday blocks automated clients, its sitemaps included
            for name, pat in SITEMAP_PATTERNS.items():
                if name == "target":
                    continue  # site-specific pattern; too generic for auto-detection
                n = sum(1 for u in locs if _re.search(pat, u))
                if n >= 3:
                    return {"token": f"{sm}|{name}", "jobs_in_sitemap": n}
    return None


async def detect_sitemaps_async(companies):
    http = Polite(per_host=2, spacing=0.4, timeout=25)
    covered = {c["name"] for c in companies if c.get("ats") == "sitemap"}
    targets = [c for c in companies if c["name"] not in covered and (
        c.get("ats") == "workday" or str(c.get("status", "")).startswith(("unsupported", "not_found")))]
    sem = asyncio.Semaphore(20)

    async def one(c):
        async with sem:
            try:
                return c, await _detect_sitemap(http, c)
            except Exception:
                return c, None
    try:
        res = await asyncio.gather(*(one(c) for c in targets))
    finally:
        await http.aclose()
    added = []
    for c, hit in res:
        if hit:
            added.append({"name": c["name"], "industry": c["industry"], "domain": c["domain"], "tags": c.get("tags", []),
                          "ats": "sitemap", "token": hit["token"], "status": "ok", "how": "sitemap-detect",
                          "jobs_in_sitemap": hit["jobs_in_sitemap"]})
    return targets, added


def run_sitemaps():
    companies = yaml.safe_load(UNIVERSE.read_text())["companies"]
    targets, added = asyncio.run(detect_sitemaps_async(companies))
    write(companies + added)
    return targets, added
