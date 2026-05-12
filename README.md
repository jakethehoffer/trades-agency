# Trades Agency

Toronto-focused AI receptionist + Google Business + review automation service.
This repo contains the lead-gen, outreach, and delivery automation.

## Setup

```powershell
uv venv
.\.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"
Copy-Item .env.example .env
# Edit .env and add your GOOGLE_PLACES_API_KEY
```

## Run lead-gen for one category

```powershell
python -m trades_agency.leadgen.cli run --category "HVAC contractor" --city Toronto
```

Output: `data/leads.db` (SQLite) and `data/leads-export.csv`.
