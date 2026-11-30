"""Records tokens and estimated cost of every Claude call, so the digest can show actual spend."""
from datetime import datetime

from radar.config import ET

# $ per million tokens: (input, output, cache read, cache write). Cached Nov 2026 list prices.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-opus-5": (5.00, 25.00, 0.50, 6.25),
    "claude-opus-4-8": (5.00, 25.00, 0.50, 6.25),
}

SCHEMA = """CREATE TABLE IF NOT EXISTS api_usage (
  et_date TEXT, model TEXT, purpose TEXT, calls INTEGER, input INTEGER, output INTEGER,
  cache_read INTEGER, cache_write INTEGER, cost REAL, PRIMARY KEY (et_date, model, purpose))"""


def cost(model, u) -> float:
    p = PRICES.get(model) or next((v for k, v in PRICES.items() if model.startswith(k)), PRICES["claude-opus-5-5"])
    return ((u.get("input", 0) * p[0] + u.get("output", 0) * p[1] + u.get("cache_read", 0) * p[2]
             + u.get("cache_write", 0) * p[3]) / 1e6)


def from_response(resp) -> dict:
    u = resp.usage
    return {"model": getattr(resp, "model", "") or "", "input": u.input_tokens or 0, "output": u.output_tokens or 0,
            "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
            "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0}


def record(con, purpose: str, items: list[dict]):
    if not items:
        return
    con.execute(SCHEMA)
    day = datetime.now(ET).date().isoformat()
    agg = {}
    for it in items:
        k = it["model"]
        a = agg.setdefault(k, {"calls": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0})
        a["calls"] += 1
        for f in ("input", "output", "cache_read", "cache_write"):
            a[f] += it[f]
    for model, a in agg.items():
        c = cost(model, a)
        con.execute("""INSERT INTO api_usage VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(et_date, model, purpose) DO UPDATE SET calls=calls+excluded.calls, input=input+excluded.input,
            output=output+excluded.output, cache_read=cache_read+excluded.cache_read,
            cache_write=cache_write+excluded.cache_write, cost=cost+excluded.cost""",
                    (day, model, purpose, a["calls"], a["input"], a["output"], a["cache_read"], a["cache_write"], c))
    con.commit()


def spend_line(con, et_date: str) -> str:
    con.execute(SCHEMA)
    rows = con.execute("SELECT purpose, SUM(calls), SUM(cost) FROM api_usage WHERE et_date=? GROUP BY purpose",
                       (et_date,)).fetchall()
    if not rows:
        return f"Claude spend {et_date}: $0.00"
    total = sum(r[2] for r in rows)
    parts = ", ".join(f"{r[0]} {r[1]} calls ${r[2]:.2f}" for r in rows)
    return f"Claude spend {et_date}: ${total:.2f} ({parts})"
