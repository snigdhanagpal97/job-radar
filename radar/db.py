import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from radar.config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  job_key TEXT PRIMARY KEY,          -- dedup key: normalized company|title|location|url
  company TEXT NOT NULL,
  company_norm TEXT NOT NULL,
  title TEXT NOT NULL,
  location TEXT,
  url TEXT,
  url_norm TEXT,
  source TEXT NOT NULL,              -- first source that saw it
  tier INTEGER NOT NULL,
  posted_at TEXT,                    -- what the ATS claims (not trusted for "new")
  first_seen_at TEXT NOT NULL,       -- our source of truth
  last_seen_at TEXT NOT NULL,
  description TEXT,
  pay TEXT,
  deadline TEXT,
  raw TEXT,
  prefilter INTEGER DEFAULT 0,       -- 1 = passed broad keyword filter
  backlog INTEGER DEFAULT 0,         -- 1 = part of the first full backfill
  classification TEXT,               -- JSON from Claude
  advice TEXT,                       -- JSON from Claude
  digested_on TEXT                   -- ET date it was emailed
);
CREATE INDEX IF NOT EXISTS jobs_first_seen ON jobs(first_seen_at);
CREATE INDEX IF NOT EXISTS jobs_url ON jobs(url_norm);
CREATE TABLE IF NOT EXISTS sightings (
  job_key TEXT, source TEXT, tier INTEGER, seen_at TEXT,
  PRIMARY KEY (job_key, source)
);
CREATE TABLE IF NOT EXISTS source_runs (
  run_at TEXT, source TEXT, ok INTEGER, n_jobs INTEGER, error TEXT
);
CREATE INDEX IF NOT EXISTS source_runs_src ON source_runs(source, run_at);
CREATE TABLE IF NOT EXISTS digests (
  et_date TEXT, sent_at TEXT, n_roles INTEGER, kind TEXT, PRIMARY KEY (et_date, kind)
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path=None) -> sqlite3.Connection:
    from pathlib import Path
    p = Path(path) if path else DB_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


@contextmanager
def tx(con):
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise


def upsert_job(con, job: dict, now: str) -> bool:
    """Insert or refresh a job. Returns True if it is new to us."""
    row = con.execute("SELECT job_key FROM jobs WHERE job_key=?", (job["job_key"],)).fetchone()
    if not row and job.get("url_norm"):
        # Same posting reached through another source with slightly different company/title/location text.
        row = con.execute("SELECT job_key FROM jobs WHERE url_norm=?", (job["url_norm"],)).fetchone()
        if row:
            job["job_key"] = row["job_key"]
    con.execute(
        "INSERT OR IGNORE INTO sightings(job_key, source, tier, seen_at) VALUES (?,?,?,?)",
        (job["job_key"], job["source"], job["tier"], now),
    )
    if row:
        con.execute(
            "UPDATE jobs SET last_seen_at=?, description=COALESCE(description, ?), pay=COALESCE(pay, ?),"
            " deadline=COALESCE(deadline, ?), prefilter=MAX(prefilter, ?) WHERE job_key=?",
            (now, job.get("description"), job.get("pay"), job.get("deadline"), int(job.get("prefilter", 0)), job["job_key"]),
        )
        return False
    con.execute(
        "INSERT INTO jobs(job_key, company, company_norm, title, location, url, url_norm, source, tier, posted_at,"
        " first_seen_at, last_seen_at, description, pay, deadline, raw, prefilter, backlog)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (job["job_key"], job["company"], job["company_norm"], job["title"], job.get("location"), job.get("url"), job.get("url_norm"),
         job["source"], job["tier"], job.get("posted_at"), now, now, job.get("description"), job.get("pay"),
         job.get("deadline"), json.dumps(job.get("raw"))[:20000] if job.get("raw") else None,
         int(job.get("prefilter", 0)), int(job.get("backlog", 0))),
    )
    return True


def get_kv(con, k, default=None):
    r = con.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return json.loads(r["v"]) if r else default


def set_kv(con, k, v):
    con.execute("INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)", (k, json.dumps(v)))
