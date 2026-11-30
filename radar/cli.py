import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone

from radar import db
from radar.config import OUT


def _poll(con, a, backlog=False):
    from radar.sources import load_universe, poll
    s = poll(con, load_universe(), include_tier2=not getattr(a, "no_tier2", False), only=getattr(a, "only", None),
             backlog=backlog, full_workday=getattr(a, "full_workday", False) or backlog)
    print(f"poll: sources={s['sources']} failed={len(s['failed'])} jobs_seen={s['jobs_seen']} new_in_scope={len(s['new'])}")
    for name, sid, n, err in sorted(s["results"], key=lambda r: (r[3] is None, r[0])):
        if err or getattr(a, "only", None):
            print(f"  {'FAIL' if err else 'ok  '} {name:32} {sid[:60]:60} n={n} {err or ''}")
    return s


def _enrich(con):
    from radar.advise import advise_pending
    from radar.classify import classify_pending
    print(f"classified: {classify_pending(con)}  advised: {advise_pending(con)}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="radar")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("detect", help="rebuild company universe + ATS detection")
    d.add_argument("--only", nargs="*")
    for name in ("poll", "run"):
        x = sub.add_parser(name, help="poll all sources" + (" then classify + advise" if name == "run" else ""))
        x.add_argument("--only", nargs="*")
        x.add_argument("--no-tier2", action="store_true")
        x.add_argument("--full-workday", action="store_true", help="poll every Workday company (slow)")
    sub.add_parser("enrich", help="classify + advise anything pending")
    g = sub.add_parser("digest", help="build (and send) the daily digest")
    g.add_argument("--send", action="store_true", help="send if the once-per-day guard allows")
    g.add_argument("--force", action="store_true", help="ignore the guard")
    g.add_argument("--sample", action="store_true", help="sample digest from backlog roles: labeled, does not mark the day sent")
    g.add_argument("--hours", type=int, default=24)
    g.add_argument("--audit", action="store_true", help="append the weekly miss audit")
    b = sub.add_parser("backfill", help="first run: poll everything, classify, export sheet CSV + coverage, mark seen")
    b.add_argument("--skip-poll", action="store_true")
    sub.add_parser("stats", help="DB counts")
    sub.add_parser("selftest", help="classify + advise one sample posting with the configured Claude models")
    a = p.parse_args(argv)
    con = db.connect()

    if a.cmd == "detect":
        from radar.universe import build, h1b
        res = build.run(a.only)
        has = h1b.annotate(res)
        build.write(res)
        print(json.dumps(Counter(c["status"] for c in res), indent=1), "h1b data:", has)
    elif a.cmd == "poll":
        _poll(con, a)
    elif a.cmd == "run":
        _poll(con, a)
        _enrich(con)
    elif a.cmd == "enrich":
        _enrich(con)
    elif a.cmd == "digest":
        from radar import audit, digest
        now = datetime.now(timezone.utc)
        extra = audit.html_section(audit.tier2_only(con)) if (a.audit or now.astimezone(digest.ET).weekday() == 6) else ""
        d = digest.build(con, now, window_hours=a.hours, extra_html=extra, include_backlog=a.sample,
                         max_roles=25 if a.sample else None)
        if a.sample:
            d["subject"] = "[SAMPLE] " + d["subject"]
        OUT.mkdir(exist_ok=True)
        (OUT / "digest.html").write_text(d["html"])
        csv_path, n_csv = digest.daily_csv(con, now, a.hours)
        print(f"csv: {csv_path} ({n_csv} rows)")
        print(d["subject"], "|", d["text"].splitlines()[2])
        if a.send or a.force:
            ok, why = (True, "forced") if a.force else digest.should_send(con, now)
            if not ok:
                print("not sending:", why)
                return
            digest.send(d["subject"], d["html"], d["text"], attachments=[csv_path])
            if not a.sample:
                day = why if why != "forced" else now.astimezone(digest.ET).date().isoformat()
                digest.mark_sent(con, day, d["n"])
                digest.mark_late_sent(con, d["late"], day)
            print("sent")
    elif a.cmd == "backfill":
        from radar import backfill
        if a.skip_poll:
            run_at = con.execute("SELECT MAX(run_at) FROM source_runs").fetchone()[0]
        else:
            s = _poll(con, argparse.Namespace(), backlog=True)
            run_at = s["run_at"]
        n = con.execute("UPDATE jobs SET backlog=1 WHERE backlog IN (0, 2)").rowcount  # everything so far is backlog = seen
        con.commit()
        _enrich(con)
        rs = backfill.rows(con)
        path = backfill.write_csv(rs)
        cov = backfill.coverage(con, run_at)
        (OUT / "coverage.md").write_text(backfill.coverage_md(cov))
        print(f"backlog rows={len(rs)} csv={path} coverage={OUT / 'coverage.md'} marked_seen={n}")
    elif a.cmd == "selftest":
        import anthropic
        from radar import advise, classify, usage
        from radar.config import ADVISE_MODEL, CLASSIFY_MODEL
        job = {"company": "Example Marketplace", "title": "Product Manager Intern, MBA (Summer 2027)", "location": "Seattle, WA",
               "pay": "$55/hr", "url": "https://example.com/job", "description":
               "Summer 2027 internship for current MBA students graduating Dec 2027 to Jun 2028. Own pricing and promotions "
               "experiments for our marketplace, partner with data science on demand forecasting. Sponsorship available."}
        client = classify._client()
        c, u1 = classify.classify_llm(client, job)
        c["bucket"] = classify.eligibility_bucket(c, job["title"])
        print("classify", CLASSIFY_MODEL, json.dumps(c), "cost $%.4f" % usage.cost(u1["model"], u1))
        a, u2 = advise.advise_llm(client, job, c)
        print("advise", ADVISE_MODEL, json.dumps({k: a[k] for k in ("base", "swaps", "keywords", "rule_notes")})[:900],
              "cost $%.4f" % usage.cost(u2["model"], u2))
    elif a.cmd == "stats":
        q = lambda s: con.execute(s).fetchone()[0]
        print(json.dumps({"jobs": q("SELECT COUNT(*) FROM jobs"), "in_scope": q("SELECT COUNT(*) FROM jobs WHERE prefilter=1"),
                          "classified": q("SELECT COUNT(*) FROM jobs WHERE classification IS NOT NULL"),
                          "backlog": q("SELECT COUNT(*) FROM jobs WHERE backlog=1"),
                          "runs": q("SELECT COUNT(DISTINCT run_at) FROM source_runs")}, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
