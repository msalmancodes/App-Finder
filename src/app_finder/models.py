from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class JobPosting(BaseModel):
    title: str
    company: str
    location: str | None = None
    salary_range: str | None = None
    work_mode: Literal["remote", "hybrid", "onsite", "unknown"] = "unknown"
    source: Literal["jobright", "linkedin"]
    url: str
    date_posted: date | None = None
    date_found: date = Field(default_factory=date.today)
    status: str = "New"
    relevance_score: float | None = None
    notes: str = ""
    description: str = ""


class ScrapeResult(BaseModel):
    jobs: list[JobPosting] = []
    source: str
    errors: list[str] = []
    timestamp: str = ""
