"""Contacts per company from the outreach CRM, if it exists (SQLite or CSV). Best effort, read only."""
import csv
import sqlite3

from radar.config import DATA, OUTREACH_CRM
from radar.normalize import company_norm


def load() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}

    def add(company, name, title=""):
        if company and name:
            out.setdefault(company_norm(company), []).append(f"{name}{' (' + title + ')' if title else ''}")
    csv_path = DATA / "contacts.csv"
    if csv_path.exists():
        for r in csv.DictReader(open(csv_path)):
            add(r.get("company"), r.get("name"), r.get("title", ""))
    if OUTREACH_CRM.exists():
        try:
            con = sqlite3.connect(f"file:{OUTREACH_CRM}?mode=ro", uri=True)
            for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                cols = [c[1] for c in con.execute(f"PRAGMA table_info('{t}')")]
                if "company" in cols and "name" in cols:
                    title = "title" if "title" in cols else "''"
                    for company, name, ttl in con.execute(f"SELECT company, name, {title} FROM '{t}'"):
                        add(company, name, ttl or "")
        except sqlite3.Error:
            pass
    return out
