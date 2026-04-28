from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def load_config() -> dict:
    config_path = PROJECT_ROOT / "config" / "config.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)


def get_env(key: str) -> str:
    import os

    val = os.getenv(key, "")
    if not val:
        logging.warning(f"Environment variable {key} is not set")
    return val


async def run_login(source: str, config: dict) -> None:
    """Run headed login for a specific source to establish cookies."""
    if source == "jobright":
        from app_finder.scrapers.jobright import JobrightScraper

        scraper = JobrightScraper(
            config=config,
            credentials={"email": get_env("JOBRIGHT_EMAIL"), "password": get_env("JOBRIGHT_PASSWORD")},
        )
    elif source == "linkedin":
        from app_finder.scrapers.linkedin import LinkedInScraper

        scraper = LinkedInScraper(
            config=config,
            credentials={"email": get_env("LINKEDIN_EMAIL"), "password": get_env("LINKEDIN_PASSWORD")},
        )
    else:
        logging.error(f"Unknown source: {source}")
        return

    print(f"Opening {source} login in browser... Complete any 2FA/CAPTCHA manually.")
    await scraper.login(headless=False)
    print(f"Login successful! Session saved for {source}.")


async def run_setup(config: dict) -> None:
    """Create the Notion database."""
    from app_finder.notion.schema import create_job_database
    from notion_client import Client

    token = get_env("NOTION_TOKEN")
    parent_page_id = get_env("NOTION_PARENT_PAGE_ID")

    if not token or not parent_page_id:
        print("Error: Set NOTION_TOKEN and NOTION_PARENT_PAGE_ID in config/.env")
        sys.exit(1)

    notion = Client(auth=token)
    db_id = create_job_database(notion, parent_page_id)

    # Save database ID to config
    config_path = PROJECT_ROOT / "config" / "config.yaml"
    config["notion"]["database_id"] = db_id
    with open(config_path, "w") as f:
        yaml.dump(config, f, default_flow_style=False, sort_keys=False)

    print(f"Notion database created! ID: {db_id}")
    print("Database ID saved to config/config.yaml")


async def run_scrape(config: dict, source: str | None = None) -> None:
    """Main scraping pipeline."""
    from app_finder.dedup import deduplicate
    from app_finder.models import JobPosting
    from app_finder.notion.client import NotionJobTracker
    from app_finder.resume.parser import extract_resume_keywords, score_job

    logger = logging.getLogger(__name__)

    # Check Notion config
    token = get_env("NOTION_TOKEN")
    db_id = config.get("notion", {}).get("database_id", "")
    if not token or not db_id:
        print("Error: Run 'app-finder --setup' first to create the Notion database.")
        sys.exit(1)

    tracker = NotionJobTracker(token=token, database_id=db_id)

    # Get existing URLs for dedup
    logger.info("Fetching existing job URLs from Notion...")
    existing_urls = tracker.query_existing_urls()

    # Load resume keywords
    resume_path = config.get("relevance", {}).get("resume_path", "")
    resume_keywords: set[str] = set()
    if resume_path:
        full_path = str(PROJECT_ROOT / resume_path)
        resume_keywords = extract_resume_keywords(full_path)

    config_keywords = config.get("relevance", {}).get("keywords", [])
    target_roles = config.get("search", {}).get("roles", [])

    # Scrape jobs
    all_jobs: list[JobPosting] = []

    if source is None or source == "jobright":
        try:
            from app_finder.scrapers.jobright import JobrightScraper

            scraper = JobrightScraper(
                config=config,
                credentials={
                    "email": get_env("JOBRIGHT_EMAIL"),
                    "password": get_env("JOBRIGHT_PASSWORD"),
                },
            )
            jobs = await scraper.scrape()
            all_jobs.extend(jobs)
            logger.info(f"Jobright: {len(jobs)} jobs scraped")
        except Exception as e:
            logger.error(f"Jobright scraper failed: {e}")

    if source is None or source == "linkedin":
        try:
            from app_finder.scrapers.linkedin import LinkedInScraper

            scraper = LinkedInScraper(
                config=config,
                credentials={
                    "email": get_env("LINKEDIN_EMAIL"),
                    "password": get_env("LINKEDIN_PASSWORD"),
                },
            )
            jobs = await scraper.scrape()
            all_jobs.extend(jobs)
            logger.info(f"LinkedIn: {len(jobs)} jobs scraped")
        except Exception as e:
            logger.error(f"LinkedIn scraper failed: {e}")

    if not all_jobs:
        logger.info("No jobs found in this run.")
        _save_run_log(0, 0)
        return

    # Deduplicate
    unique_jobs = deduplicate(all_jobs, existing_urls)
    logger.info(f"After dedup: {len(unique_jobs)} new jobs (from {len(all_jobs)} total)")

    if not unique_jobs:
        logger.info("No new jobs to add.")
        _save_run_log(len(all_jobs), 0)
        return

    # Score relevance
    for job in unique_jobs:
        job.relevance_score = score_job(job, resume_keywords, config_keywords, target_roles)

    # Sort by relevance (highest first)
    unique_jobs.sort(key=lambda j: j.relevance_score or 0, reverse=True)

    # Filter by minimum relevance threshold
    min_score = config.get("relevance", {}).get("min_score", 0.0)
    if min_score > 0:
        before = len(unique_jobs)
        unique_jobs = [j for j in unique_jobs if (j.relevance_score or 0) >= min_score]
        dropped = before - len(unique_jobs)
        if dropped:
            logger.info(f"Filtered out {dropped} jobs below relevance {min_score}; {len(unique_jobs)} remaining.")

    if not unique_jobs:
        logger.info("No jobs passed the relevance threshold.")
        _save_run_log(len(all_jobs), 0)
        return

    # Push to Notion
    logger.info(f"Adding {len(unique_jobs)} jobs to Notion...")
    added = tracker.add_jobs(unique_jobs)

    # Summary
    jobright_count = sum(1 for j in unique_jobs if j.source == "jobright")
    linkedin_count = sum(1 for j in unique_jobs if j.source == "linkedin")
    logger.info(
        f"Done! Added {added} jobs to Notion "
        f"({jobright_count} from Jobright, {linkedin_count} from LinkedIn)"
    )

    _save_run_log(len(all_jobs), added)


def _save_run_log(total_scraped: int, added_to_notion: int) -> None:
    log_path = PROJECT_ROOT / "data" / "last_run.json"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    log_data = {
        "timestamp": datetime.now().isoformat(),
        "total_scraped": total_scraped,
        "added_to_notion": added_to_notion,
    }

    # Append to history
    history: list = []
    if log_path.exists():
        try:
            with open(log_path) as f:
                history = json.load(f)
        except (json.JSONDecodeError, TypeError):
            history = []

    history.append(log_data)
    # Keep last 100 runs
    history = history[-100:]

    with open(log_path, "w") as f:
        json.dump(history, f, indent=2)


def export_cookies(source: str) -> None:
    """Print saved cookies JSON for pasting into GitHub Actions secrets."""
    state_path = PROJECT_ROOT / "data" / "browser_state" / f"{source}_state.json"
    if not state_path.exists():
        print(f"No saved cookies for {source}. Run 'app-finder --login {source}' first.")
        sys.exit(1)
    with open(state_path) as f:
        content = f.read()
    print(f"\nCopy the following into your GitHub secret '{source.upper()}_COOKIES':\n")
    print(content)


def cli() -> None:
    setup_logging()

    # Load .env from config directory
    env_path = PROJECT_ROOT / "config" / ".env"
    if env_path.exists():
        load_dotenv(env_path)
    else:
        # Also check project root
        load_dotenv(PROJECT_ROOT / ".env")

    config = load_config()

    parser = argparse.ArgumentParser(description="App Finder - Job Scraper & Tracker")
    parser.add_argument("--setup", action="store_true", help="Create Notion database (one-time)")
    parser.add_argument("--login", choices=["jobright", "linkedin"], help="Run headed login to save session")
    parser.add_argument("--source", choices=["jobright", "linkedin"], help="Scrape only one source")
    parser.add_argument("--export-cookies", choices=["jobright", "linkedin"], help="Print saved cookies for use in GitHub Actions secrets")
    args = parser.parse_args()

    if args.setup:
        asyncio.run(run_setup(config))
    elif args.login:
        asyncio.run(run_login(args.login, config))
    elif args.export_cookies:
        export_cookies(args.export_cookies)
    else:
        asyncio.run(run_scrape(config, source=args.source))


if __name__ == "__main__":
    cli()
