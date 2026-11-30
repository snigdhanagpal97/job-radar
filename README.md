# Job Radar

A daily 6am email of every new Summer 2027 MBA internship (Product Management, Product Marketing, Strategy, and
Operations) across tech, retail, CPG, healthcare, industrials, logistics, finance and media. Each role comes with
which of your base resumes to use and 2 to 3 bullet swaps taken only from your own bullet bank.

Runs free on GitHub Actions (about 1,700 of the 2,000 free private-repo minutes a month) plus about $0.50 a day of
Claude API calls.

## How it works

- **Coverage (missing a role is the worst failure):**
  - Tier 1, direct polling: Greenhouse, Lever, Ashby, SmartRecruiters, Workable and Oracle job APIs; Amazon,
    Microsoft, TikTok, Google and Apple career sites; and careers-site sitemaps (Phenom, TalentBrew) for companies
    without a public API. About 300 sources across a 760-company universe.
  - Tier 2, safety net: the SimplifyJobs Summer 2027 list and job-alert emails (LinkedIn, Indeed, Simplify,
    Handshake) read from Gmail over IMAP. LinkedIn is never scraped.
  - "New" means first seen by the radar (SQLite `first_seen_at`), not the posted date the job board claims.
- **Classification:** Claude Haiku 5.5 extracts eligibility (MBA vs undergrad-only, graduation window, CS degree
  required, sponsorship language), function, fit 1 to 10, pay and deadline. Roles that look ineligible go to a
  collapsed "probably not eligible" list. Nothing is dropped silently.
- **Resume advice:** Claude Opus 5.5 picks a base resume and bullet swaps. Code then re-checks every swap: unknown
  codes, bullets already on the resume, conflicting pairs and banned topics are dropped; unverified figures are
  flagged; wording is always copied exactly from the bank.
- **Digest:** subject `N new roles | date`, a health line (`Sources OK: X/Y. Failed: ...`), every role sorted West
  Coast high-fit first, and a CSV of every role attached. It sends even when there are zero roles, so silence
  never means breakage. Sundays add a miss audit: roles that only alerts found.

## Known limits

- **Workday** returns HTTP 429 to automated clients after the first request, from home and cloud IPs alike. The
  radar does not work around bot protection, so Workday companies are covered through careers-site sitemaps where
  they exist, Simplify and alert emails.
- Some companies (Meta, Uber, many iCIMS/SuccessFactors sites) have no public feed at all. See `docs/ALERTS.md` for
  alerts that cover them.

## Set up your own copy

1. **Create a private repo from this one** (Use this template, or clone and push). Keep it private: it will hold
   your resumes. Every workflow refuses to run if the repo is public (`scripts/check_private.py`).
2. Replace the example files with your own:
   - `resumes/profile.md`: your background, used to score fit
   - `resumes/bullet_bank.yaml`: every bullet you have, with codes and fit labels
   - `resumes/tech_pm.md`, `strategy_consulting.md`, `ops_supply_chain.md`, `pmm.md`: your base resumes
   - `data/applied.yaml`: where you already applied; `data/watchlist.yaml`: companies and roles that must be found
3. Add secrets under Settings > Secrets and variables > Actions: `ANTHROPIC_API_KEY`, `GMAIL_APP_PASSWORD`
   (a Gmail app password), and a repository variable `RADAR_EMAIL` with the Gmail address to send from and to.
4. Run the **backfill** workflow once. It polls everything, emails a `[SAMPLE]` digest and uploads the full backlog
   as a CSV.
5. When the sample looks right, set the repository variable `RADAR_ENABLED=true` to switch on the schedules.
6. Set up the alerts in `docs/ALERTS.md`.

## Local commands

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
python -m radar run         # poll every source, classify and advise new roles
python -m radar digest      # build out/digest.html and the CSV (add --send to email it)
python -m radar backfill    # full backlog CSV + coverage report
python -m radar detect      # rebuild the company universe and detect each company's job board
.venv/bin/python -m pytest tests
```

Design notes: `docs/PLAN.md`.
