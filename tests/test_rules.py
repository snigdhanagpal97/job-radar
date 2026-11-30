from radar import bank
from radar.normalize import job_key, location_norm, west_coast_rank, url_norm
from radar.prefilter import prefilter


def test_prefilter_generous():
    assert prefilter("2027 MBA Leadership Development Program (MLDP) Intern")[0]
    assert prefilter("Product Manager Intern, MBA")[0]
    assert prefilter("Summer 2027 Strategy & Operations Intern")[0]
    assert prefilter("Operations Graduate Program")[0]
    assert not prefilter("Software Engineer Intern")[0]
    assert not prefilter("Senior Product Manager")[0]


def test_dedup_key_stable_across_sources():
    assert job_key("Uber Technologies, Inc.", "Product Manager Intern", "San Francisco, CA") == \
        job_key("Uber", "Product Manager - Intern", "San Francisco, California, United States")
    assert url_norm("https://x.com/a/?utm_source=li&id=3") == url_norm("https://X.com/a?id=3")


def test_west_coast():
    assert west_coast_rank("Seattle, WA") == 0
    assert west_coast_rank("New York, NY") == 2
    assert location_norm("US, WA, Seattle") in ("wa", "seattle")


def test_advice_rules_enforced():
    adv = {"base_reason": "x — y", "keywords": ["a"], "swaps": [
        {"remove_code": "D1", "add_code": "ZZ9", "why": "made up"},
        {"remove_code": "G5", "add_code": "A5", "why": "already in base"},
        {"remove_code": "G5", "add_code": "C2", "why": "conflicts with D1 kept in base"},
        {"remove_code": "K1", "add_code": "E2", "why": "pricing"},
    ]}
    out = bank.check_advice(adv, "tech_pm")
    assert [s["add_code"] for s in out["swaps"]] == ["E2"]
    assert out["swaps"][0]["add_text"] == bank.bullets()["E2"]["text"]
    assert "—" not in out["base_reason"]


def test_pmm_falls_back_to_tech_pm():
    assert bank.resolve_base("PMM") == ("tech_pm", "PMM base not added yet; using Tech PM")


def test_unverified_flagged():
    out = bank.check_advice({"base_reason": "", "keywords": [], "swaps": [{"remove_code": "F1", "add_code": "F2", "why": "p"}]},
                            "strategy_consulting")
    assert out["swaps"][0]["unverified"] is True


def test_prefilter_full_time_and_swe():
    assert not prefilter("Product Strategist Graduate (Global Monetization) - 2027 Start (MBA)")[0]
    assert not prefilter("Backend Software Engineer Intern - Product Infrastructure")[0]
    assert prefilter("Product Operations Intern (TikTok Shop) - 2027 Summer (MBA)")[0]
    assert prefilter("Inbound Product Manager (Masters Summer 2027)")[0]


def test_new_source_first_run_goes_to_late_section(tmp_path):
    from radar import db
    from radar.normalize import make_job
    con = db.connect(tmp_path / "t.db")
    # simulate the bookkeeping poll() does for a source with no earlier successful run
    had_ok = {s for (s,) in con.execute("SELECT DISTINCT source FROM source_runs WHERE ok=1")}
    first_time = "sitemap:x" not in had_ok
    j = make_job(company="Blizzard", title="Blizzard 2027 Summer Internships MBA", location=None, url="u", source="sitemap:x", tier=1)
    j["prefilter"], j["backlog"] = 1, (2 if first_time else 0)
    db.upsert_job(con, j, "2026-11-29T00:00:00+00:00")
    assert con.execute("SELECT backlog FROM jobs").fetchone()[0] == 2


def test_foreign_slug_country_detected():
    from radar.geo import FOREIGN, is_us
    assert FOREIGN.search("Business Analyst I Intern Colombia")
    assert not is_us("Singapore")
    assert is_us(None)
