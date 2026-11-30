import os
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RESUMES = ROOT / "resumes"
OUT = ROOT / "out"
DB_PATH = Path(os.environ.get("RADAR_DB", DATA / "radar.db"))
UNIVERSE = ROOT / "radar" / "universe" / "companies.yaml"

ET = ZoneInfo("America/New_York")
EMAIL = os.environ.get("RADAR_EMAIL", "")
GMAIL_APP_PASSWORD = os.environ.get("GMAIL_APP_PASSWORD", "")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
CLASSIFY_MODEL = os.environ.get("RADAR_CLASSIFY_MODEL", "claude-haiku-5-5")  # simple extraction: cheapest model
ADVISE_MODEL = os.environ.get("RADAR_ADVISE_MODEL", "claude-opus-5-5")  # resume advice: quality matters
DESC_CHARS = int(os.environ.get("RADAR_DESC_CHARS", "6000"))  # description sent to Claude (requirements sit early)
ADVISE_MIN_FIT = int(os.environ.get("RADAR_ADVISE_MIN_FIT", "6"))
OUTREACH_CRM = Path(os.environ.get("RADAR_CRM", ROOT.parent / "outreacher" / "data" / "crm.db"))

# A source normally returning jobs that returns zero this many runs in a row is flagged.
ZERO_STREAK_FLAG = 2
WEST_COAST = ["san francisco", "south san francisco", "sf", "bay area", "palo alto", "menlo park", "mountain view",
              "sunnyvale", "san jose", "santa clara", "cupertino", "redwood city", "san mateo", "oakland",
              "berkeley", "emeryville", "foster city", "burlingame", "milpitas", "fremont", "los gatos",
              "seattle", "bellevue", "redmond", "kirkland", "bothell", "los angeles", "santa monica",
              "culver city", "playa vista", "burbank", "irvine", "el segundo", "pasadena", "glendale",
              "long beach", "hawthorne", ", ca", "california", ", wa", "washington state"]

# Workday answers one automated request per network and returns 429 after that (tested Nov 2026 from a Mac
# and from GitHub runners, even 20s apart; a single request per run was also refused). Workday polling is therefore
# OFF by default (set RADAR_WD_PRIORITY=1 to try one request per run). Workday companies are covered by careers-site
# sitemaps where they exist (Target, Amgen), Simplify, and LinkedIn company alerts (docs/ALERTS.md).
WD_SPACING = float(os.environ.get("RADAR_WD_SPACING", "6"))       # seconds between any two Workday requests
WD_PRIORITY_PER_RUN = int(os.environ.get("RADAR_WD_PRIORITY", "0"))  # sanity/applied companies per run
WD_REST_PER_RUN = int(os.environ.get("RADAR_WD_REST", "0"))          # all other Workday companies per run
WD_PRIORITY_TAGS = {"sanity", "applied"}
