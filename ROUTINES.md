# Cloud routines

This project has **no active cloud routine**.

## History

A daily lead-scan routine was created on 2026-05-17 (in the arbitrage project's `RemoteTrigger` setup) targeting `jakethehoffer/trades-agency` via `gh api`. It was disabled the same day because **this project is local-only** — there is no GitHub remote, so `gh api repos/jakethehoffer/trades-agency/...` returns 404 and the routine could only produce "Shape C — pipeline data inaccessible" stub reports.

In addition, the actual lead-gen run requires `GOOGLE_PLACES_API_KEY` and must happen on the local machine — even with GitHub access, the cloud routine couldn't refresh leads itself.

If a routine becomes useful in the future, the prerequisite is either:

1. Push this repo to GitHub so the cloud routine can read `data/leads-export.csv`, or
2. Add a local sync helper (pattern in arbitrage at `scripts/infra/sync_codex_pressure_state.py`) that mirrors a small lead-status summary (total, never-contacted, new today, top picks) into the arbitrage repo's `data/cross_project_reports/leads/` so a cloud routine can read it without direct repo access.
