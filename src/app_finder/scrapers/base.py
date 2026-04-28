from __future__ import annotations

import asyncio
import logging
import random
import re
from abc import ABC, abstractmethod
from datetime import date, timedelta
from pathlib import Path

from playwright.async_api import BrowserContext, async_playwright

from app_finder.models import JobPosting

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parents[3] / "data"


def parse_relative_date(s: str | None, now: date | None = None) -> date | None:
    """'1 hour ago', '2 days ago', 'yesterday', 'just now' -> a concrete date."""
    if not s:
        return None
    today = now or date.today()
    text = s.strip().lower()
    if "just now" in text or "minute" in text or "hour" in text or "today" in text:
        return today
    if "yesterday" in text:
        return today - timedelta(days=1)
    m = re.search(r"(\d+)\s+(day|week|month)s?\s+ago", text)
    if not m:
        return None
    n = int(m.group(1))
    unit = m.group(2)
    if unit == "day":
        return today - timedelta(days=n)
    if unit == "week":
        return today - timedelta(weeks=n)
    # month: approximate as 30 days
    return today - timedelta(days=n * 30)


class BaseScraper(ABC):
    """Base class for job site scrapers with Playwright session management."""

    name: str = "base"
    login_url: str = ""
    check_url: str = ""  # URL to verify session is valid

    def __init__(self, config: dict, credentials: dict) -> None:
        self.config = config
        self.credentials = credentials
        self.state_path = DATA_DIR / "browser_state" / f"{self.name}_state.json"
        self.state_path.parent.mkdir(parents=True, exist_ok=True)

    async def _delay(self, low: float = 2.0, high: float = 5.0) -> None:
        await asyncio.sleep(random.uniform(low, high))

    async def _create_context(self, playwright, headless: bool = True) -> BrowserContext:
        browser = await playwright.chromium.launch(headless=headless)
        context = await browser.new_context(
            storage_state=str(self.state_path) if self.state_path.exists() else None,
            viewport={"width": 1920, "height": 1080},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        return context

    async def _save_state(self, context: BrowserContext) -> None:
        await context.storage_state(path=str(self.state_path))
        logger.info(f"[{self.name}] Session state saved to {self.state_path}")

    async def _is_session_valid(self, context: BrowserContext) -> bool:
        """Check if stored session is still valid by loading a protected page."""
        if not self.check_url or not self.state_path.exists():
            return False
        page = await context.new_page()
        try:
            await page.goto(self.check_url, wait_until="domcontentloaded", timeout=15000)
            valid = await self._check_logged_in(page)
            return valid
        except Exception:
            return False
        finally:
            await page.close()

    @abstractmethod
    async def _check_logged_in(self, page) -> bool:
        """Return True if the page indicates a logged-in session."""
        ...

    @abstractmethod
    async def _perform_login(self, context: BrowserContext) -> None:
        """Perform login flow using credentials."""
        ...

    @abstractmethod
    async def _scrape_jobs(self, context: BrowserContext) -> list[JobPosting]:
        """Scrape job listings from the site."""
        ...

    async def login(self, headless: bool = False) -> None:
        """Run login flow in headed mode so user can handle 2FA/CAPTCHA."""
        async with async_playwright() as p:
            context = await self._create_context(p, headless=headless)
            try:
                await self._perform_login(context)
                await self._save_state(context)
                logger.info(f"[{self.name}] Login successful, session saved.")
            finally:
                await context.browser.close()

    async def scrape(self) -> list[JobPosting]:
        """Main entry: ensure session, then scrape jobs."""
        async with async_playwright() as p:
            context = await self._create_context(p, headless=True)
            try:
                if not await self._is_session_valid(context):
                    logger.info(f"[{self.name}] Session expired, re-logging in...")
                    await self._perform_login(context)
                    await self._save_state(context)

                jobs = await self._scrape_jobs(context)
                await self._save_state(context)
                logger.info(f"[{self.name}] Scraped {len(jobs)} jobs.")
                return jobs
            except Exception as e:
                logger.error(f"[{self.name}] Scrape failed: {e}")
                # Save screenshot for debugging
                try:
                    pages = context.pages
                    if pages:
                        screenshot_path = DATA_DIR / "logs" / f"{self.name}_error.png"
                        await pages[0].screenshot(path=str(screenshot_path))
                        logger.error(f"[{self.name}] Screenshot saved: {screenshot_path}")
                except Exception:
                    pass
                return []
            finally:
                await context.browser.close()
