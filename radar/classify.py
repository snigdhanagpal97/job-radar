"""Phase 2: Claude extracts eligibility, function, fit and pay for each pre-filtered posting.

Each job is classified once and cached in jobs.classification. Without ANTHROPIC_API_KEY the
rule-based fallback runs instead and every result is labeled low confidence.
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor

from radar import usage
from radar.config import ANTHROPIC_API_KEY, CLASSIFY_MODEL, DESC_CHARS
from radar.normalize import title_norm

def _load_profile() -> str:
    """The candidate's background for scoring fit. Lives in resumes/profile.md (private, never in code)."""
    from radar.config import RESUMES
    p = RESUMES / "profile.md"
    return p.read_text().strip() if p.exists() else "Candidate: (add resumes/profile.md)"


PROFILE = _load_profile()

INSTRUCTIONS = """You screen internship postings for the candidate above. Read the posting and return JSON only.
Rules:
- is_summer_2027_internship: "yes" if it is an internship (or MBA summer associate/analyst program) for summer 2027;
  "no" if it is clearly full-time, or clearly for summer 2026 or earlier; "unclear" otherwise.
- degree_level: "mba" if it targets MBA students; "grad_any" if any graduate/master's student qualifies;
  "undergrad_only" if it requires current undergrads/bachelor's students only; "unclear" if not stated.
- grad_window_ok: does a May 2028 graduation fit the stated window? "yes", "no", or "unclear" if not stated.
- cs_degree_required: true only if a CS/engineering degree or deep coding is a hard requirement.
- sponsorship: "offers", "no_sponsorship" (will not sponsor now or in future), "citizenship_required", or "not_stated".
- function: "PM", "PMM", "Strategy" (incl. BizOps, Strategy & Ops, Growth, GTM, Corp Strategy, Corp Dev,
  Strategic Finance with a strategy angle), "Ops" (operations, supply chain, leadership development programs), or "Other".
- fit_score 1-10 against the candidate's background (10 = pricing/marketplace/e-commerce/forecasting/AI product role
  for MBAs). fit_reason: one short sentence, no em dashes.
- pay: as written in the posting, else "". deadline: application deadline if stated (YYYY-MM-DD if possible), else "".
- confidence: "low" if the posting text is thin or you had to guess on eligibility or function, else "high".
Never invent facts that are not in the posting."""

SCHEMA = {
    "type": "object",
    "properties": {
        "is_summer_2027_internship": {"type": "string", "enum": ["yes", "no", "unclear"]},
        "degree_level": {"type": "string", "enum": ["mba", "grad_any", "undergrad_only", "unclear"]},
        "grad_window_ok": {"type": "string", "enum": ["yes", "no", "unclear"]},
        "grad_window_text": {"type": "string"},
        "cs_degree_required": {"type": "boolean"},
        "sponsorship": {"type": "string", "enum": ["offers", "no_sponsorship", "citizenship_required", "not_stated"]},
        "function": {"type": "string", "enum": ["PM", "PMM", "Strategy", "Ops", "Other"]},
        "fit_score": {"type": "integer"},
        "fit_reason": {"type": "string"},
        "pay": {"type": "string"},
        "deadline": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "low"]},
    },
    "required": ["is_summer_2027_internship", "degree_level", "grad_window_ok", "grad_window_text", "cs_degree_required",
                 "sponsorship", "function", "fit_score", "fit_reason", "pay", "deadline", "confidence"],
    "additionalProperties": False,
}


def _client():
    import anthropic
    return anthropic.Anthropic(api_key=ANTHROPIC_API_KEY, max_retries=4)


def _posting_text(job) -> str:
    desc = (job.get("description") or "")[:DESC_CHARS]
    return (f"Company: {job['company']}\nTitle: {job['title']}\nLocation: {job.get('location') or ''}\n"
            f"Pay listed: {job.get('pay') or ''}\nURL: {job.get('url') or ''}\n\nPosting:\n{desc or '(no description available)'}")


def create(client, model, kwargs):
    """Server-side refusal fallback where the model supports it (not Haiku 5.5)."""
    import anthropic
    if model.startswith(("claude-opus", "claude-sonnet", "claude-fable")):
        try:
            return client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
        except anthropic.BadRequestError:
            pass
    return client.messages.create(**kwargs)


def classify_llm(client, job) -> tuple[dict, dict | None]:
    kwargs = dict(
        model=CLASSIFY_MODEL,
        max_tokens=2000,
        system=[{"type": "text", "text": PROFILE + "\n\n" + INSTRUCTIONS, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": _posting_text(job)}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
    )
    resp = create(client, CLASSIFY_MODEL, kwargs)
    u = usage.from_response(resp)
    if resp.stop_reason == "refusal":
        out = classify_rules(job)
        out["note"] = "Claude declined; rule-based guess"
        return out, u
    text = next(b.text for b in resp.content if b.type == "text")
    out = json.loads(text)
    out["fit_score"] = max(1, min(10, int(out["fit_score"])))
    out["fit_reason"] = out["fit_reason"].replace("—", ",").replace("–", "-")
    out["source"] = "claude"
    return out, u


def classify_rules(job) -> dict:
    """Fallback used without an API key. Deliberately generous; always low confidence."""
    t = job["title"].lower()
    d = (job.get("description") or "").lower()
    both = t + " " + d
    if re.search(r"product market|pmm|marketing", t):
        fn = "PMM"
    elif re.search(r"product", t):
        fn = "PM"
    elif re.search(r"strateg|bizops|business operations|growth|gtm|go-to-market|corporate development|finance", t):
        fn = "Strategy"
    elif re.search(r"operation|supply chain|logistics|leadership development|procurement|planning", t):
        fn = "Ops"
    else:
        fn = "Other"
    mba = bool(re.search(r"\bmba\b|master of business", both))
    undergrad = bool(re.search(r"(pursuing|enrolled in) (a )?(bachelor|undergraduate)", d)) and not mba
    spons = "not_stated"
    if re.search(r"(not|unable to) (provide|offer|sponsor)[^.]{0,40}sponsor|without (the need for )?(current or future )?sponsorship", d):
        spons = "no_sponsorship"
    if re.search(r"u\.?s\.? citizen(ship)? (is )?required|must be a u\.?s\.? citizen|security clearance", d):
        spons = "citizenship_required"
    is27 = "yes" if "2027" in both else ("no" if re.search(r"summer 202[4-6]\b", t) else "unclear")
    score = 5 + (2 if mba else 0) + (1 if fn in ("PM", "PMM", "Strategy") else 0) + \
        (1 if re.search(r"pricing|marketplace|e-?commerce|forecast|supply chain|ai\b|retail", both) else 0)
    return {"is_summer_2027_internship": is27, "degree_level": "mba" if mba else ("undergrad_only" if undergrad else "unclear"),
            "grad_window_ok": "unclear", "grad_window_text": "", "cs_degree_required": bool(re.search(r"computer science (degree )?required", d)),
            "sponsorship": spons, "function": fn, "fit_score": min(score, 10), "fit_reason": "Rule-based estimate (no Claude key yet).",
            "pay": job.get("pay") or "", "deadline": job.get("deadline") or "", "confidence": "low", "source": "rules"}


def eligibility_bucket(c: dict, title: str = "") -> str:
    """'eligible', 'probably_not' (undergrad-only / CS-required / wrong term), or 'eligible_low' when unsure."""
    if re.search(r"(?i)\bundergrad", title) and not re.search(r"(?i)\bmba|graduate|master", title.replace("Undergraduate", "")):
        return "probably_not"
    if c["degree_level"] == "undergrad_only" or c["cs_degree_required"] or c["is_summer_2027_internship"] == "no" \
            or c["grad_window_ok"] == "no":
        return "probably_not"
    if c["confidence"] == "low" or c["is_summer_2027_internship"] == "unclear" or c["degree_level"] == "unclear":
        return "eligible_low"
    return "eligible"


def _sibling_key(j) -> str:
    """Same company + same title = same posting listed in several cities: classify once."""
    return f"{j['company_norm']}|{title_norm(j['title'])}"


def classify_pending(con, limit=None, workers=6) -> int:
    rows = con.execute("SELECT * FROM jobs WHERE prefilter=1 AND classification IS NULL ORDER BY first_seen_at DESC"
                       + (f" LIMIT {int(limit)}" if limit else "")).fetchall()
    jobs = [dict(r) for r in rows]
    if not jobs:
        return 0
    # Reuse a sibling classified earlier, else classify one representative per group (longest description).
    done = {}
    for r in con.execute("SELECT company_norm, title, classification FROM jobs WHERE classification IS NOT NULL"):
        done.setdefault(_sibling_key(dict(r)), json.loads(r["classification"]))
    groups = {}
    for j in jobs:
        groups.setdefault(_sibling_key(j), []).append(j)
    reps = [max(g, key=lambda j: len(j.get("description") or "")) for k, g in groups.items() if k not in done]
    used = []
    if ANTHROPIC_API_KEY and reps:
        client = _client()

        def work(j):
            try:
                out, u = classify_llm(client, j)
                return j, out, u
            except Exception as e:
                out = classify_rules(j)
                out["note"] = f"Claude error, rule-based guess: {type(e).__name__}: {str(e)[:160]}"
                return j, out, None
        with ThreadPoolExecutor(workers) as ex:
            rep_results = list(ex.map(work, reps))
        used = [u for _, _, u in rep_results if u]
        usage.record(con, "classify", used)
        errs = [c.get("note") for _, c, u in rep_results if not u]
        print(f"classify: {len(reps)} Claude calls for {len(jobs)} roles ({CLASSIFY_MODEL}); errors={len(errs)} {errs[:2]}")
    else:
        rep_results = [(j, classify_rules(j), None) for j in reps]
    for j, c, _ in rep_results:
        done[_sibling_key(j)] = c
    results = []
    for k, g in groups.items():
        for j in g:
            c = dict(done[k])
            if c.get("pay") and j.get("pay") and c["pay"] != j["pay"]:
                c["pay"] = j["pay"]  # pay can differ by city
            results.append((j, c))
    for j, c in results:
        c["bucket"] = eligibility_bucket(c, j["title"])
        con.execute("UPDATE jobs SET classification=?, pay=COALESCE(NULLIF(pay,''), ?), deadline=COALESCE(NULLIF(deadline,''), ?)"
                    " WHERE job_key=?", (json.dumps(c), c.get("pay") or None, c.get("deadline") or None, j["job_key"]))
    con.commit()
    return len(results)
