from __future__ import annotations

import logging
import time

from notion_client import Client

from app_finder.models import JobPosting

logger = logging.getLogger(__name__)


class NotionJobTracker:
    """Wrapper around Notion API for the Job Tracker database."""

    def __init__(self, token: str, database_id: str) -> None:
        self.client = Client(auth=token)
        self.database_id = database_id
        self._data_source_id: str | None = None

    def _get_data_source_id(self) -> str:
        if self._data_source_id is None:
            db = self.client.databases.retrieve(database_id=self.database_id)
            sources = db.get("data_sources") or []
            if not sources:
                raise RuntimeError(
                    f"Notion database {self.database_id} has no data sources"
                )
            self._data_source_id = sources[0]["id"]
        return self._data_source_id

    def add_job(self, job: JobPosting) -> str:
        """Add a job posting to the Notion database. Returns the page ID."""
        properties: dict = {
            "Job Title": {"title": [{"text": {"content": job.title}}]},
            "Company": {"rich_text": [{"text": {"content": job.company}}]},
            "Source": {"select": {"name": job.source.capitalize()}},
            "URL": {"url": job.url},
            "Date Found": {"date": {"start": job.date_found.isoformat()}},
            "Status": {"status": {"name": job.status}},
            "Work Mode": {"select": {"name": job.work_mode.capitalize()}},
        }

        if job.location:
            properties["Location"] = {"rich_text": [{"text": {"content": job.location}}]}
        if job.salary_range:
            properties["Salary Range"] = {"rich_text": [{"text": {"content": job.salary_range}}]}
        if job.date_posted:
            properties["Date Posted"] = {"date": {"start": job.date_posted.isoformat()}}
        if job.relevance_score is not None:
            properties["Relevance Score"] = {"number": job.relevance_score}
        notes_parts = []
        if job.notes:
            notes_parts.append(job.notes)
        if job.description:
            notes_parts.append(job.description)
        notes_text = "\n\n".join(notes_parts)
        if notes_text:
            # Notion rich_text has a 2000-char per-block limit.
            properties["Notes"] = {"rich_text": [{"text": {"content": notes_text[:1900]}}]}

        response = self.client.pages.create(
            parent={"database_id": self.database_id},
            properties=properties,
        )
        return response["id"]

    def add_jobs(self, jobs: list[JobPosting]) -> int:
        """Add multiple jobs with rate limiting. Returns count of successfully added."""
        added = 0
        for job in jobs:
            try:
                self.add_job(job)
                added += 1
                time.sleep(0.35)  # Notion rate limit: ~3 req/sec
            except Exception as e:
                logger.error(f"Failed to add job '{job.title}' at {job.company}: {e}")
        return added

    def query_existing_urls(self) -> set[str]:
        """Fetch all existing job URLs from the database for deduplication."""
        urls: set[str] = set()
        has_more = True
        start_cursor = None
        data_source_id = self._get_data_source_id()

        while has_more:
            kwargs: dict = {
                "data_source_id": data_source_id,
                "filter": {
                    "property": "URL",
                    "url": {"is_not_empty": True},
                },
                "page_size": 100,
            }
            if start_cursor:
                kwargs["start_cursor"] = start_cursor

            response = self.client.data_sources.query(**kwargs)

            for page in response["results"]:
                url = page["properties"]["URL"].get("url")
                if url:
                    urls.add(url)

            has_more = response.get("has_more", False)
            start_cursor = response.get("next_cursor")

        logger.info(f"Found {len(urls)} existing job URLs in Notion.")
        return urls

    def update_job_status(self, page_id: str, status: str) -> None:
        """Update the status of a job posting."""
        self.client.pages.update(
            page_id=page_id,
            properties={"Status": {"status": {"name": status}}},
        )
