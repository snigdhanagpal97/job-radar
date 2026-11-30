"""H-1B sponsor flag from the USCIS H-1B Employer Data Hub.

uscis.gov refuses automated downloads (HTTP 403), so the radar reads exports you save by hand:
  https://www.uscis.gov/tools/reports-and-studies/h-1b-employer-data-hub  ->  "Download" CSV per fiscal year
Put them in data/h1b/ (any filename ending .csv). Columns differ by year; all approval columns are summed.
"""
import csv
import re
from collections import defaultdict
from pathlib import Path

from radar.config import DATA
from radar.normalize import company_norm

H1B_DIR = DATA / "h1b"


def load_counts(folder: Path = H1B_DIR) -> dict[str, int]:
    counts = defaultdict(int)
    for f in sorted(folder.glob("*.csv")):
        with open(f, newline="", encoding="utf-8-sig", errors="replace") as fh:
            sample = fh.read(4096)
            fh.seek(0)
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t")
            for row in csv.DictReader(fh, dialect=dialect):
                name = next((v for k, v in row.items() if k and "employer" in k.lower()), None)
                if not name:
                    continue
                n = 0
                for k, v in row.items():
                    if k and "approval" in k.lower():
                        try:
                            n += int(str(v).replace(",", "") or 0)
                        except ValueError:
                            pass
                counts[company_norm(name)] += n
    return dict(counts)


def match(company: str, counts: dict[str, int]) -> int:
    key = company_norm(company)
    if not key or not counts:
        return 0
    total = counts.get(key, 0)
    pref = key + " "
    total += sum(v for k, v in counts.items() if k.startswith(pref))
    return total


def annotate(companies: list[dict]) -> bool:
    """Adds h1b_approvals and h1b_sponsor to each company. Returns False if no data files exist."""
    counts = load_counts() if H1B_DIR.exists() else {}
    for c in companies:
        if counts:
            n = match(c["name"], counts)
            c["h1b_approvals"] = n
            c["h1b_sponsor"] = "yes" if n > 0 else "no"
        else:
            c.setdefault("h1b_sponsor", "unknown")
    return bool(counts)
