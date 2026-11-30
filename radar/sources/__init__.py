"""Run every source, write results into the one jobs table, and record per-source health."""
import asyncio
import time

import yaml

from radar import db
from radar.config import (UNIVERSE, WD_PRIORITY_PER_RUN, WD_PRIORITY_TAGS, WD_REST_PER_RUN, WD_SPACING)
from radar.http import Polite
from radar.sources import ats, custom, gmail_alerts, simplify

ADAPTERS = {**ats.ADAPTERS, **custom.ADAPTERS}


def load_universe(path=UNIVERSE):
    with open(path) as f:
        return yaml.safe_load(f)["companies"]


def pollable(companies):
    """One poll per distinct source (LinkedIn shares Microsoft's site, Twitch/Zoox share Amazon's)."""
    seen, out = set(), []
    for c in companies:
        if c.get("ats") in ADAPTERS and c.get("token") and not str(c.get("status", "ok")).startswith(("unsupported", "not_found")):
            sid = (c["ats"], c["token"])
            if sid not in seen:
                seen.add(sid)
                out.append(c)
    return out


async def _run_one(http, co):
    t0 = time.monotonic()
    try:
        jobs = await asyncio.wait_for(ADAPTERS[co["ats"]](http, co), timeout=600)
        return co, jobs, None, time.monotonic() - t0
    except Exception as e:  # one broken source must never stop the run
        return co, [], f"{type(e).__name__}: {e}"[:300], time.monotonic() - t0


def workday_selection(con, companies, full=False):
    """Pick this run's Workday companies: a rotating slice of the priority (sanity/applied) list plus a
    rotating slice of everyone else. Workday rate-limits bursts, so it never gets the whole list at once
    except in a full backfill. Rotation offsets live in the kv table."""
    wd = [c for c in pollable(companies) if c["ats"] == "workday"]
    if full:
        return wd
    prio = sorted([c for c in wd if WD_PRIORITY_TAGS & set(c.get("tags") or [])], key=lambda c: c["name"])
    rest = sorted([c for c in wd if c not in prio], key=lambda c: c["name"])
    picked = []
    for key, group, n in (("wd_prio_offset", prio, WD_PRIORITY_PER_RUN), ("wd_rest_offset", rest, WD_REST_PER_RUN)):
        if not group:
            continue
        off = db.get_kv(con, key, 0) % len(group)
        take = [group[(off + i) % len(group)] for i in range(min(n, len(group)))]
        picked += take
        db.set_kv(con, key, (off + len(take)) % len(group))
    con.commit()
    return picked


async def _run_workday(companies):
    """Strictly serial, WD_SPACING seconds between requests across all Workday tenants."""
    http = Polite(spacing=WD_SPACING, one_host=True)
    out = []
    try:
        for c in companies:
            out.append(await _run_one(http, c))
    finally:
        await http.aclose()
    return out


async def poll_async(companies, include_tier2=True, only=None, workday=()):
    http = Polite(per_host=3, spacing=0.4)
    targets = [c for c in pollable(companies) if c["ats"] != "workday" and (not only or c["name"] in only)]
    results = []
    try:
        wd_task = asyncio.create_task(_run_workday(list(workday)))
        tasks = [_run_one(http, c) for c in targets]
        for fut in asyncio.as_completed(tasks):
            results.append(await fut)
        results += await wd_task
        if include_tier2:
            try:
                results.append(({"name": "Simplify (Tier 2)", "ats": "simplify", "token": "simplify"},
                                await simplify.fetch(http), None, 0))
            except Exception as e:
                results.append(({"name": "Simplify (Tier 2)", "ats": "simplify", "token": "simplify"}, [], str(e)[:300], 0))
    finally:
        await http.aclose()
    if include_tier2:
        try:
            jobs = await asyncio.to_thread(gmail_alerts.fetch)
            results.append(({"name": "Gmail alerts (Tier 2)", "ats": "gmail", "token": "gmail"}, jobs, None, 0))
        except Exception as e:
            results.append(({"name": "Gmail alerts (Tier 2)", "ats": "gmail", "token": "gmail"}, [], str(e)[:300], 0))
    return results


def source_id(co):
    return f"{co['ats']}:{co['token']}"


def poll(con, companies, include_tier2=True, only=None, backlog=False, full_workday=False):
    """Poll everything (Workday: this run's rotation slice), upsert jobs. Returns summary dict."""
    wd = workday_selection(con, companies, full=full_workday or bool(only))
    if only:
        wd = [c for c in wd if c["name"] in only]
    known = {r[0] for r in con.execute("SELECT url_norm FROM jobs WHERE source LIKE 'workday:%'")}
    wd = [{**c, "_known": known, "_queries": (("MBA", 1),)} for c in wd]
    results = asyncio.run(poll_async(companies, include_tier2, only, workday=wd))
    now = db.now_iso()
    new_keys, total = [], 0
    had_ok = {s for (s,) in con.execute("SELECT DISTINCT source FROM source_runs WHERE ok=1")}
    with db.tx(con):
        for co, jobs, err, _ in results:
            # A source's first successful run returns its whole existing backlog: mark it seen, not "new".
            first_time = not err and source_id(co) not in had_ok
            con.execute("INSERT INTO source_runs(run_at, source, ok, n_jobs, error) VALUES (?,?,?,?,?)",
                        (now, source_id(co), 0 if err else 1, len(jobs), err))
            for j in jobs:
                total += 1
                if not j.get("prefilter"):
                    continue  # only store in-scope candidates; keeps the DB small
                # 1 = backfill (already reported in the sheet). 2 = already open when a NEW source first saw it:
                # not "new", but the backfill missed it, so the next digest lists it once in its own section.
                j["backlog"] = 1 if backlog else (2 if first_time else 0)
                if db.upsert_job(con, j, now):
                    new_keys.append(j["job_key"])
        # One-time retro fix for sources added before the rule above (Nov 29, 2026 sitemaps).
        con.execute("""UPDATE jobs SET backlog=2 WHERE backlog=0 AND source LIKE 'sitemap:%' AND first_seen_at =
                       (SELECT MIN(run_at) FROM source_runs WHERE ok=1 AND source LIKE 'sitemap:%')""")
    return {"run_at": now, "sources": len(results), "failed": [(source_id(c), e) for c, _, e, _ in results if e],
            "jobs_seen": total, "new": new_keys, "results": [(c["name"], source_id(c), len(j), e) for c, j, e, _ in results]}
