# Cloud routines

This project has **one active cloud routine** that reads a synced mirror of this project's state:

## Trades-agency daily lead scan

- **Trigger ID:** `trig_01FdzLCVPn6yFqCCtykfmDiU` (managed in the user's arbitrage project's `RemoteTrigger` setup)
- **Schedule:** daily at 1pm America/Toronto (cron `0 17 * * *` UTC)
- **Input:** `data/diagnostics/trades_agency_state.json` in the arbitrage repo, mirrored every 30 min by a local Windows task (`ArbitrageTradesAgencyStateSync`) that parses this project's CSV exports
- **Output:** writes `data/cross_project_reports/leads/YYYYMMDDTHHMMSSZ.md` in the arbitrage repo with a 4-shape decision tree (A: fresh leads + outreach pending / B: pipeline healthy + no new leads today / C: pipeline stale / D: mirror stale or data dir missing)
- **NOT delivered to Telegram** — Telegram is reserved for the user's arbitrage project alerts

## How it works (and why this exists)

This project is **local-only** — no GitHub remote — so a cloud routine can't `gh api` its state. Instead, a local Windows scheduled task (`ArbitrageTradesAgencyStateSync`) runs every 30 min on the user's machine and:

1. Parses `data/leads-export.csv`, `leads-qualified.csv`, `leads-scored.csv`, `outreach-drafts.csv`
2. Extracts a small JSON summary: volume (raw / qualified / scored / drafts / ripe_for_outreach), competitor_detection counts, distribution by city/category/lane, top 10 picks by score, last_fetched_at, last_outreach_draft_at
3. Writes the summary to `data/diagnostics/trades_agency_state.json` in the arbitrage repo
4. Commits + pushes to arbitrage's origin/main if the content changed semantically

The cloud routine reads that file and composes a daily report. The user reads the report in the arbitrage repo's `data/cross_project_reports/leads/` directory.

## Privacy

The mirror **intentionally omits** per-lead phone numbers, addresses, top-review text, and outreach SMS bodies. The cloud routine only sees aggregate counts + sanitized top-pick metadata (name, category, city, rating, review_count, score, website_present). Lead PII never leaves the local machine.

## When something looks wrong

| Symptom in the cloud report | Likely cause | Fix |
|---|---|---|
| Shape D ("Mirror stale") with `mirrored_at_utc` > 2h old | Local sync task disabled or laptop asleep too long | `Get-ScheduledTask -TaskName ArbitrageTradesAgencyStateSync \| Get-ScheduledTaskInfo` |
| Shape D with `_status: trades_agency_data_dir_missing` | Project moved or data dir deleted | Verify `C:\Users\14jak\GitHub\trades-agency\data\` exists |
| Shape C ("Pipeline stale") with `last_fetched_at` > 7d ago | Lead-gen pipeline hasn't run in a week | `python -m trades_agency.leadgen run --category <X> --city Toronto` |
| Shape B every day with `outreach_drafts == 20` (or some small fixed N) | Drafting step paused | Run the outreach-draft generator locally |

## To modify the routine

The routine prompt lives in the trigger config (`job_config.ccr.events[0].data.message.content`). Edit via the arbitrage project's Claude Code on the Web environment or the `RemoteTrigger update` API.

If the schema of the CSV exports changes in a way that breaks the sync script, edit `scripts/infra/sync_trades_agency_state.py` in the arbitrage repo.

## History

- **2026-05-17 (created):** Initial routine targeted `gh api repos/jakethehoffer/trades-agency/...` and produced only "Shape C — pipeline data inaccessible" stub reports because this project is local-only.
- **2026-05-17 (rewired):** Built the sync infrastructure (`ArbitrageTradesAgencyStateSync` + `sync_trades_agency_state.py` + `data/diagnostics/trades_agency_state.json` + new prompt). Routine now reads real local lead-gen state.
