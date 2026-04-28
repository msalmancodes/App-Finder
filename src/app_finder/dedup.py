from __future__ import annotations

import logging
from urllib.parse import urlparse, urlunparse

from rapidfuzz import fuzz

from app_finder.models import JobPosting

logger = logging.getLogger(__name__)


def normalize_url(url: str) -> str:
    """Strip query params and trailing slashes for comparison."""
    parsed = urlparse(url)
    clean = urlunparse((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", "", ""))
    return clean.lower()


def deduplicate(
    new_jobs: list[JobPosting],
    existing_urls: set[str],
) -> list[JobPosting]:
    """Remove duplicates based on URL and fuzzy title+company matching."""
    # Normalize existing URLs
    normalized_existing = {normalize_url(u) for u in existing_urls}

    unique: list[JobPosting] = []
    seen_signatures: list[str] = []

    for job in new_jobs:
        # Layer 1: URL match
        norm_url = normalize_url(job.url)
        if norm_url in normalized_existing:
            logger.debug(f"Dedup (URL): {job.title} at {job.company}")
            continue

        # Layer 2: Fuzzy title+company match
        sig = f"{job.title.lower().strip()} || {job.company.lower().strip()}"
        is_dup = False
        for existing_sig in seen_signatures:
            if fuzz.token_sort_ratio(sig, existing_sig) > 90:
                logger.debug(f"Dedup (fuzzy): {job.title} at {job.company}")
                is_dup = True
                break

        if is_dup:
            continue

        seen_signatures.append(sig)
        normalized_existing.add(norm_url)
        unique.append(job)

    removed = len(new_jobs) - len(unique)
    if removed:
        logger.info(f"Dedup removed {removed} duplicate(s), {len(unique)} unique jobs remaining.")

    return unique
