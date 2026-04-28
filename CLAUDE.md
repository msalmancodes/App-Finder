# App Finder

Automated job scraper & application tracker. Scrapes Jobright.ai and LinkedIn via Playwright, deduplicates, scores relevance against user's resume, and pushes to a Notion database.

## Tech Stack
- **Language:** Python 3.12, packaged with `uv`
- **Scraping:** Playwright (async, Chromium)
- **Storage:** Notion API (`notion-client` SDK)
- **Scheduling:** GitHub Actions (primary), macOS launchd (local fallback)
- **Models:** Pydantic v2

## Project Layout
- `src/app_finder/main.py` — CLI entry point & orchestrator
- `src/app_finder/scrapers/` — Playwright scrapers (base class + jobright + linkedin)
- `src/app_finder/notion/` — Notion DB schema creation & CRUD client
- `src/app_finder/resume/` — PDF resume parser & keyword-based relevance scoring
- `src/app_finder/dedup.py` — URL + fuzzy title/company deduplication
- `config/config.yaml` — search roles, locations, keywords, Notion DB ID
- `config/.env` — credentials (gitignored)
- `.github/workflows/scrape.yml` — GitHub Actions cron (3x/day)
- `launchd/com.appfinder.plist` — macOS local scheduling

## CLI Commands
```
uv run app-finder              # full scrape run
uv run app-finder --setup      # create Notion database (one-time)
uv run app-finder --login jobright|linkedin  # headed browser login
uv run app-finder --export-cookies jobright|linkedin  # print cookies for GH secrets
uv run app-finder --source jobright|linkedin  # scrape single source
```

## Key Patterns
- Scrapers use Playwright `storage_state` for persistent sessions (saved to `data/browser_state/`)
- Dedup is two-layer: exact URL match + rapidfuzz title/company (>90% threshold)
- Notion rate limiting: 350ms delay between inserts
- Anti-bot: realistic user agent, random delays (2-8s), conservative limits (50 jobright / 30 linkedin per run)
- Scraper selectors are multi-strategy (tries several CSS selectors with fallbacks) since site HTML may change

## User Context
- Target roles: AI Engineering, ML Engineering, Data Science, Software Engineering
- User has accounts on both Jobright.ai and LinkedIn
- Notion MCP is set up for interactive queries via Claude Code
