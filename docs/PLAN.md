# Job Radar: build plan

## Decisions

| Area | Choice | Why |
|---|---|---|
| Language | Python 3.12 (httpx, PyYAML, anthropic) | Fast to build, good HTTP + email stdlib |
| State store | SQLite file `data/radar.db`, committed to a separate `state` branch by the workflow | `first_seen_at` must survive forever. Actions cache and artifacts can be evicted, which would make old roles look new. Keeping it off `main` stops history noise in code commits. |
| Scheduling | GitHub Actions cron (UTC), private repo | No server to run. Poll every 3h, digest guard at 09:00 and 10:00 UTC covering both EST and EDT |
| Email | Gmail SMTP and IMAP with an app password (`GMAIL_APP_PASSWORD` secret) | Same secret sends the digest and reads alert emails |
| Classification | Claude API (`ANTHROPIC_API_KEY` secret), cached per job in SQLite | Each posting is classified once, so cost stays small |
| Backfill delivery | Google Sheet created via the Google Drive connector from a CSV | No Google service account needed |

## Folder structure

```
radar/
  config.py         paths, timezone, constants, secrets from env
  db.py             SQLite schema: companies, jobs, sightings, source_runs, digests
  normalize.py      company/title/location normalization, dedup key, West Coast rank
  http.py           polite HTTP client: per-host rate limit, retries, honors 429
  sources/          one module per ATS + custom sites + Simplify + Gmail alerts
  universe/         company universe (YAML), ATS detection, H-1B data
  prefilter.py      broad keyword pre-filter
  classify.py       Claude extraction + scoring
  bank.py           bullet bank loader and rule checks
  advise.py         per-role resume advice (Claude, bank-only, post-checked)
  digest.py         HTML email build + send-once guard
  health.py         source health, anomaly detection
  backfill.py       full backlog -> CSV -> Google Sheet, coverage report
  cli.py            python -m radar {poll,digest,audit,backfill,detect,...}
resumes/            base resumes (.md), bullet_bank.yaml, pdf/
data/               applied.yaml (don't re-apply list); radar.db lives on the state branch
.github/workflows/  poll.yml, digest.yml, audit.yml
.githooks/          pre-commit privacy guard
```

## Privacy guard

`scripts/check_private.py` asks the GitHub API whether the repo is private. The pre-commit hook runs it whenever a file under `resumes/` is staged and blocks the commit if the repo is public or the check fails. Every workflow runs the same check first and stops if the repo is public.

## Phases

0. Privacy check, resumes in place (done in this commit)
1. Sources: Tier 1 ATS polling, Tier 2 Simplify + Gmail alerts, Tier 3 company universe with ATS detection and H-1B flags
2. Claude classification
3. Resume advice
4. Digest email
5. Schedules, send-once guard, health anomalies, weekly miss audit, minutes estimate
6. Backfill to Google Sheet, coverage report, mark backlog seen, sample digest
