"""Phase 3: per-role resume advice, using ONLY the bullet bank, then checked by radar.bank.check_advice."""
import json
from concurrent.futures import ThreadPoolExecutor

from radar import bank, usage
from radar.classify import _sibling_key, create
from radar.config import ADVISE_MIN_FIT, ADVISE_MODEL, ANTHROPIC_API_KEY, DESC_CHARS

RULES = """You advise which resume edits to make for one internship posting.
Hard rules:
- Swaps come ONLY from the bullet bank below. Refer to bullets by code. Never write new bullet text.
- remove_code must be a code that is in the chosen base resume; add_code must be a bank code NOT already in it.
- 0 to 3 swaps. If nothing in the bank clearly fits better than the base, return no swaps.
- Never invent metrics, experience, tools or skills.
- Follow the BANNED TOPICS and NEVER COMBINE lists below.
- Prefer verified bullets; only pick an [UNVERIFIED] bullet if it is clearly the best fit.
- keywords: 3 to 5 terms copied from the job description that the candidate should check her resume already
  reflects truthfully. Do not suggest adding skills the candidate does not have.
- No em dashes anywhere. Plain, short sentences."""

SCHEMA = {
    "type": "object",
    "properties": {
        "base_reason": {"type": "string"},
        "swaps": {"type": "array", "items": {
            "type": "object",
            "properties": {"remove_code": {"type": "string"}, "add_code": {"type": "string"}, "why": {"type": "string"}},
            "required": ["remove_code", "add_code", "why"], "additionalProperties": False}},
        "keywords": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["base_reason", "swaps", "keywords"],
    "additionalProperties": False,
}


def _system():
    rules = bank.bank().get("rules") or {}
    extra = ("\n\nBANNED TOPICS (never attribute to the candidate): " + "; ".join(rules.get("banned_topics") or ["none"])
             + "\nNEVER COMBINE these codes on one resume: " + "; ".join("+".join(p) for p in rules.get("never_combine") or []))
    return (RULES + extra + "\n\nBULLET BANK (code, group, fit labels T=tech S=strategy O=ops, exact text):\n" + bank.bank_for_prompt())


def advise_llm(client, job, cls) -> tuple[dict, dict | None]:
    base, note = bank.resolve_base(cls["function"])
    user = (f"Chosen base resume: {bank.BASES[base]} ({base}). Codes in it: {', '.join(bank.base_codes(base))}\n"
            f"{'Note: ' + note if note else ''}\n\nPosting:\nCompany: {job['company']}\nTitle: {job['title']}\n"
            f"Function: {cls['function']}\n\n{(job.get('description') or '(no description)')[:DESC_CHARS]}")
    kwargs = dict(model=ADVISE_MODEL, max_tokens=3000,
                  system=[{"type": "text", "text": _system(), "cache_control": {"type": "ephemeral"}}],
                  messages=[{"role": "user", "content": user}],
                  output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}})
    resp = create(client, ADVISE_MODEL, kwargs)
    u = usage.from_response(resp)
    if resp.stop_reason == "refusal":
        return advise_rules(job, cls), u
    adv = json.loads(next(b.text for b in resp.content if b.type == "text"))
    adv["base"], adv["base_note"] = base, note
    return bank.check_advice(adv, base), u


def advise_rules(job, cls) -> dict:
    base, note = bank.resolve_base(cls["function"])
    reason = {"tech_pm": "Product role: leads with shipped products, AI tooling and experiments.",
              "strategy_consulting": "Strategy role: leads with senior stakeholders, problem framing and P&L outcomes.",
              "ops_supply_chain": "Ops role: leads with forecasting, allocation, inventory and process automation.",
              "pmm": "Product marketing role."}[base]
    return {"base": base, "base_note": note, "base_reason": reason, "swaps": [], "keywords": [],
            "use_base_as_is": True, "rule_notes": ["rule-based: no Claude key yet"]}


def advise_pending(con, min_bucket=("eligible", "eligible_low"), workers=4) -> int:
    """Advice only for roles worth applying to: eligible (or unsure) and fit >= ADVISE_MIN_FIT.
    Roles below that get the base-resume line only, at no API cost."""
    rows = con.execute("SELECT * FROM jobs WHERE classification IS NOT NULL AND advice IS NULL").fetchall()
    done = {}
    for r in con.execute("SELECT company_norm, title, advice FROM jobs WHERE advice IS NOT NULL"):
        a = json.loads(r["advice"])
        if "rule-based" not in " ".join(a.get("rule_notes", [])):
            done.setdefault(_sibling_key(dict(r)), a)
    todo, cheap, copies = [], [], []
    for r in rows:
        j, c = dict(r), json.loads(r["classification"])
        if c.get("bucket") not in min_bucket:
            continue
        k = _sibling_key(j)
        if k in done:
            copies.append((j, done[k]))
        elif c.get("fit_score", 0) < ADVISE_MIN_FIT:
            cheap.append((j, c))
        elif k not in {_sibling_key(t[0]) for t in todo}:
            todo.append((j, c))
        else:
            copies.append((j, None))  # filled from its sibling below
    for j, a in [(j, advise_rules(j, c)) for j, c in cheap]:
        a["rule_notes"] = [f"fit below {ADVISE_MIN_FIT}: base resume only, no tailored edits"]
        con.execute("UPDATE jobs SET advice=? WHERE job_key=?", (json.dumps(a), j["job_key"]))
    if not todo and not copies:
        con.commit()
        return len(cheap)
    res = []
    if todo and ANTHROPIC_API_KEY:
        import anthropic
        client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY, max_retries=4)

        def work(t):
            j, c = t
            try:
                a, u = advise_llm(client, j, c)
                return j, a, u
            except Exception as e:
                a = advise_rules(j, c)
                a["rule_notes"] = [f"Claude error: {type(e).__name__}"]
                return j, a, None
        with ThreadPoolExecutor(workers) as ex:
            out = list(ex.map(work, todo))
        usage.record(con, "advise", [u for _, _, u in out if u])
        res = [(j, a) for j, a, _ in out]
    elif todo:
        res = [(j, advise_rules(j, c)) for j, c in todo]
    for j, a in res:
        done[_sibling_key(j)] = a
    for j, a in copies:
        res.append((j, a or done.get(_sibling_key(j))))
    for j, a in res:
        if a:
            con.execute("UPDATE jobs SET advice=? WHERE job_key=?", (json.dumps(a), j["job_key"]))
    con.commit()
    return len(res) + len(cheap)
