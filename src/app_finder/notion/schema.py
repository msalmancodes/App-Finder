from __future__ import annotations

import logging

from notion_client import Client

logger = logging.getLogger(__name__)

WORK_MODE_OPTIONS = [
    {"name": "Remote", "color": "green"},
    {"name": "Hybrid", "color": "yellow"},
    {"name": "Onsite", "color": "orange"},
    {"name": "Unknown", "color": "gray"},
]

SOURCE_OPTIONS = [
    {"name": "Jobright", "color": "blue"},
    {"name": "LinkedIn", "color": "purple"},
]


JOB_PROPERTIES = {
    "Company": {"rich_text": {}},
    "Location": {"rich_text": {}},
    "Salary Range": {"rich_text": {}},
    "Work Mode": {"select": {"options": WORK_MODE_OPTIONS}},
    "Source": {"select": {"options": SOURCE_OPTIONS}},
    "URL": {"url": {}},
    "Date Posted": {"date": {}},
    "Date Found": {"date": {}},
    "Status": {
        "status": {
            "options": [
                {"name": "New", "color": "default"},
                {"name": "Applied", "color": "blue"},
                {"name": "Interviewing", "color": "yellow"},
                {"name": "Offer", "color": "green"},
                {"name": "Rejected", "color": "red"},
            ],
        }
    },
    "Relevance Score": {"number": {"format": "percent"}},
    "Notes": {"rich_text": {}},
}


def create_job_database(notion: Client, parent_page_id: str) -> str:
    """Create the Job Tracker database. In notion-client v3 properties live on the data source."""
    response = notion.databases.create(
        parent={"type": "page_id", "page_id": parent_page_id},
        title=[{"type": "text", "text": {"content": "Job Tracker"}}],
        icon={"type": "emoji", "emoji": "🎯"},
        properties={"Job Title": {"title": {}}},
    )
    db_id = response["id"]
    data_source_id = response["data_sources"][0]["id"]

    notion.data_sources.update(data_source_id=data_source_id, properties=JOB_PROPERTIES)
    logger.info(f"Created Notion database: {db_id}")
    return db_id
