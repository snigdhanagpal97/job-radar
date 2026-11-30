"""Source health: failures, and sources that suddenly return zero jobs when they normally have some."""
from radar.config import ZERO_STREAK_FLAG


def summarize(con, since_iso: str) -> dict:
    rows = con.execute(
        "SELECT source, run_at, ok, n_jobs, error FROM source_runs WHERE run_at >= ? ORDER BY run_at", (since_iso,)
    ).fetchall()
    latest = {}
    for r in rows:
        latest[r["source"]] = r
    failed, zero = [], []
    for src, r in latest.items():
        if not r["ok"]:
            failed.append((src, (r["error"] or "")[:120]))
            continue
        if r["n_jobs"] == 0:
            hist = con.execute("SELECT n_jobs FROM source_runs WHERE source=? AND ok=1 ORDER BY run_at DESC LIMIT 12",
                               (src,)).fetchall()
            recent = [h["n_jobs"] for h in hist]
            streak = 0
            for n in recent:
                if n == 0:
                    streak += 1
                else:
                    break
            if any(n > 0 for n in recent[streak:]) and streak >= ZERO_STREAK_FLAG:
                zero.append((src, f"0 jobs for {streak} runs (normally has some)"))
    total = len(latest)
    bad = {s for s, _ in failed} | {s for s, _ in zero}
    return {"total": total, "ok": total - len(bad), "failed": failed, "zero": zero}


def _names():
    try:
        from radar.sources import load_universe, source_id
        m = {}
        for c in load_universe():
            if c.get("ats") and c.get("token"):
                m.setdefault(source_id(c), c["name"])
        m.update({"simplify:simplify": "Simplify", "gmail:gmail": "Gmail alerts"})
        return m
    except Exception:
        return {}


def line(h: dict, limit: int = 15) -> str:
    n = _names()
    items = [n.get(s, s) for s, _ in h["failed"]] + [f"{n.get(s, s)} (zero jobs)" for s, _ in h["zero"]]
    more = f" and {len(items) - limit} more" if len(items) > limit else ""
    return f"Sources OK: {h['ok']}/{h['total']}. Failed: {', '.join(items[:limit]) + more if items else 'none'}"
