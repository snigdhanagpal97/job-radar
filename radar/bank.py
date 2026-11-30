"""Bullet bank + base resumes, and the hard rules every piece of advice is checked against."""
import re
from functools import lru_cache

import yaml

from radar.config import RESUMES

BASES = {"tech_pm": "Tech PM", "pmm": "Product Marketing", "strategy_consulting": "Strategy & Consulting",
         "ops_supply_chain": "Ops & Supply Chain"}
FUNCTION_TO_BASE = {"PM": "tech_pm", "PMM": "pmm", "Strategy": "strategy_consulting", "Ops": "ops_supply_chain",
                    "Other": "tech_pm"}
def _banned():
    pats = (bank().get("rules") or {}).get("banned_patterns") or []
    return re.compile("|".join(pats), re.I) if pats else None


@lru_cache
def bank() -> dict:
    return yaml.safe_load((RESUMES / "bullet_bank.yaml").read_text())


@lru_cache
def bullets() -> dict[str, dict]:
    return {b["code"]: b for b in bank()["bullets"]}


def base_ready(base: str) -> bool:
    p = RESUMES / f"{base}.md"
    if not p.exists():
        return False
    head = p.read_text().split("---")[1] if p.read_text().startswith("---") else ""
    return "status: missing" not in head


def resolve_base(function: str) -> tuple[str, str | None]:
    """Returns (base actually used, note). PMM falls back to Tech PM until the PMM base exists."""
    base = FUNCTION_TO_BASE.get(function, "tech_pm")
    if not base_ready(base):
        return "tech_pm", "PMM base not added yet; using Tech PM"
    return base, None


@lru_cache
def base_text(base: str) -> str:
    return (RESUMES / f"{base}.md").read_text()


def base_codes(base: str) -> list[str]:
    m = re.search(r"bullet_codes:\s*\[([^\]]*)\]", base_text(base))
    return [c.strip() for c in m.group(1).split(",")] if m else []


def bank_for_prompt() -> str:
    lines = []
    for b in bank()["bullets"]:
        flag = " [UNVERIFIED: " + b.get("note", "") + "]" if b.get("unverified") else ""
        lines.append(f"{b['code']} ({b['group']}; fit {','.join(b.get('fit') or []) or '-'}): {b['text']}{flag}")
    return "\n".join(lines)


def check_advice(adv: dict, base: str) -> dict:
    """Enforce the hard rules after the model answers. Drops anything that breaks them."""
    bl = bullets()
    in_base = set(base_codes(base))
    clean, problems = [], []
    for s in adv.get("swaps", []):
        code = s.get("add_code")
        if code not in bl:
            problems.append(f"dropped swap with unknown code {code}")
            continue
        if code in in_base:
            problems.append(f"dropped swap {code}: already in base")
            continue
        banned = _banned()
        if banned and banned.search(s.get("why", "")):
            problems.append("dropped swap mentioning banned topic")
            continue
        s["add_text"] = bl[code]["text"]  # always the bank's exact wording
        s["unverified"] = bool(bl[code].get("unverified"))
        s["unverified_note"] = bl[code].get("note", "") if s["unverified"] else ""
        clean.append(s)
    # never pair capacity bullets that conflict
    codes = {s["add_code"] for s in clean} | (in_base - {s.get("remove_code") for s in clean})
    for a, b in bank()["rules"]["never_combine"]:
        if a in codes and b in codes:
            clean = [s for s in clean if s["add_code"] not in (a, b)]
            problems.append(f"dropped swap: {a} and {b} conflict")
    adv["swaps"] = clean[: bank()["rules"]["max_swaps"]]
    for k in ("base_reason",):
        adv[k] = adv.get(k, "").replace("—", ",").replace("–", "-")
    adv["keywords"] = [k.replace("—", "-") for k in adv.get("keywords", [])][:5]
    adv["rule_notes"] = problems
    adv["use_base_as_is"] = not clean
    return adv
