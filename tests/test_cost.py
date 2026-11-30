import json

from radar import advise, classify, db, usage


def _job(con, key, company, title, loc, desc="x", fit=None):
    con.execute("INSERT INTO jobs(job_key, company, company_norm, title, location, url, url_norm, source, tier,"
                " first_seen_at, last_seen_at, description, prefilter) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1)",
                (key, company, company.lower(), title, loc, f"u/{key}", f"u/{key}", "t:t", 1, "2026-01-01", "2026-01-01", desc))


def test_siblings_classified_once(tmp_path, monkeypatch):
    con = db.connect(tmp_path / "t.db")
    for i, city in enumerate(["Seattle, WA", "Los Angeles, CA", "San Jose, CA"]):
        _job(con, f"k{i}", "TikTok", "Category Manager Intern (MBA)", city, desc="long " * (i + 1))
    _job(con, "k9", "TikTok", "Product Manager Intern (MBA)", "Seattle, WA")
    calls = []

    def fake(client, j):
        calls.append(j["job_key"])
        c = classify.classify_rules(j)
        return c, {"model": "claude-haiku-5-5", "input": 1000, "output": 200, "cache_read": 0, "cache_write": 0}
    monkeypatch.setattr(classify, "ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr(classify, "_client", lambda: None)
    monkeypatch.setattr(classify, "classify_llm", fake)
    assert classify.classify_pending(con) == 4
    assert sorted(calls) == ["k2", "k9"]  # longest description represents the group
    assert con.execute("SELECT COUNT(*) FROM jobs WHERE classification IS NOT NULL").fetchone()[0] == 4
    assert "classify 2 calls" in usage.spend_line(con, con.execute("SELECT et_date FROM api_usage").fetchone()[0])


def test_low_fit_gets_no_api_call(tmp_path, monkeypatch):
    con = db.connect(tmp_path / "t.db")
    _job(con, "a", "Acme", "Strategy Intern", "Seattle, WA")
    c = {"bucket": "eligible", "fit_score": 4, "function": "Strategy"}
    con.execute("UPDATE jobs SET classification=?", (json.dumps(c),))
    monkeypatch.setattr(advise, "ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr(advise, "advise_llm", lambda *a: (_ for _ in ()).throw(AssertionError("no API call expected")))
    advise.advise_pending(con)
    a = json.loads(con.execute("SELECT advice FROM jobs").fetchone()[0])
    assert a["use_base_as_is"] and "fit below" in a["rule_notes"][0]


def test_cost_math():
    assert round(usage.cost("claude-opus-5-5", {"input": 1_000_000, "output": 100_000}), 2) == 6.00
    assert round(usage.cost("claude-haiku-5-5", {"input": 1_000_000, "output": 1_000_000}), 2) == 0.60
