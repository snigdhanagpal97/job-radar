"""Broad keyword pre-filter. Missing a posting is worse than a false positive, so this is generous."""
import re

INTERN = re.compile(r"\b(intern|interns|internship|internships|summer\s*(associate|analyst|20(26|27))|co-?op|"
                    r"mba|graduate (program|intern)|leadership development|rotational|fellowship)\b", re.I)
FUNCTION = re.compile(
    r"\b(product|marketing|pmm|strategy|strategic|strategist|operations|ops|bizops|growth|gtm|go[- ]to[- ]market|"
    r"business (development|analyst|operations)|corporate development|supply chain|logistics|procurement|sourcing|"
    r"planning|merchandis\w*|brand|category|commercial|general manag\w*|program manag\w*|pricing|revenue|"
    r"partnerships|finance|fp&a|consult\w*|e-?commerce|innovation|transformation|"
    r"leadership|manufacturing|distribution|fulfillment|retail)\b", re.I)
# Titles that are clearly not in scope even if they mention an intern keyword.
EXCLUDE = re.compile(r"\b(software engineer|swe|sde|hardware engineer|firmware|electrical engineer|mechanical engineer|"
                     r"phd|postdoc|nurse|pharmacist|physician|clinical|research scientist|machine learning engineer|"
                     r"data engineer|security engineer|tax|audit|legal|attorney|paralegal|warehouse associate|"
                     r"driver|technician|store associate|cashier|high school)\b", re.I)
MBA_HINT = re.compile(r"\b(mba|master of business|graduate business|business school|2nd[- ]year|first[- ]year mba)\b", re.I)


def prefilter(title: str, description: str | None = "") -> tuple[bool, str]:
    """Returns (keep, reason). reason is 'mba', 'title', or a reject reason."""
    t = title or ""
    d = (description or "")[:6000]
    if MBA_HINT.search(t) and not re.search(r"\b20(26|27|28) start\b", t, re.I):
        return True, "mba"
    full_time = re.search(r"\b20(26|27|28) start\b|\bnew grad\b|\bgraduate\b(?!.*program)", t, re.I) and not re.search(r"\bintern", t, re.I)
    if full_time:
        return False, "full-time-graduate"
    if EXCLUDE.search(t) and not re.search(r"product manag|product market|strateg", t, re.I):
        return False, "excluded-title"
    if not INTERN.search(t) and not re.search(r"\b(intern|internship)\b", d[:600], re.I):
        return False, "not-intern"
    if FUNCTION.search(t):
        return True, "title"
    if MBA_HINT.search(d) and INTERN.search(t):
        return True, "mba-in-description"
    return False, "no-function"
