from __future__ import annotations

import logging
import re
from datetime import date

from playwright.async_api import BrowserContext

from app_finder.models import JobPosting
from app_finder.scrapers.base import BaseScraper, parse_relative_date

logger = logging.getLogger(__name__)


def _clean_title(raw: str) -> str:
    """LinkedIn renders titles twice (visible + a11y) and appends 'with verification' badges."""
    if not raw:
        return ""
    line = raw.strip().split("\n")[0].strip()
    suffix = " with verification"
    if line.lower().endswith(suffix):
        line = line[: -len(suffix)].rstrip()
    return line


class LinkedInScraper(BaseScraper):
    name = "linkedin"
    login_url = "https://www.linkedin.com/login"
    check_url = "https://www.linkedin.com/feed/"

    async def _check_logged_in(self, page) -> bool:
        await page.wait_for_load_state("domcontentloaded")
        url = page.url
        return "feed" in url or "mynetwork" in url or "jobs" in url

    async def _perform_login(self, context: BrowserContext) -> None:
        page = await context.new_page()
        try:
            await page.goto(self.login_url, wait_until="domcontentloaded")
            await self._delay(1, 2)

            email = self.credentials.get("email")
            password = self.credentials.get("password")
            if email and password:
                try:
                    user_field = page.locator(
                        '#username, input[name="session_key"], input[autocomplete="username"]'
                    ).first
                    await user_field.fill(email, timeout=10000)
                    await self._delay(0.5, 1)

                    pw_field = page.locator(
                        '#password, input[name="session_password"], input[type="password"]'
                    ).first
                    await pw_field.fill(password, timeout=5000)
                    await self._delay(0.5, 1)

                    submit = page.locator(
                        'button[type="submit"], button[aria-label*="Sign in" i]'
                    ).first
                    await submit.click(timeout=5000)
                    logger.info("[linkedin] Submitted credentials.")
                except Exception as e:
                    logger.warning(f"[linkedin] Auto-fill failed ({e}); complete login manually.")

            # Wait for the user to land in a logged-in area.
            # Generous timeout for manual sign-in / 2FA / verification in headed mode.
            logger.info("[linkedin] Waiting for login to complete (manual completion OK)...")
            try:
                await page.wait_for_url(
                    lambda url: any(p in url for p in ("/feed", "/mynetwork", "/jobs", "/in/")),
                    timeout=300000,
                )
                logger.info("[linkedin] Login completed.")
            except Exception as e:
                raise RuntimeError(f"LinkedIn login did not complete in time: {e}")
        finally:
            await page.close()

    async def _scrape_jobs(self, context: BrowserContext) -> list[JobPosting]:
        page = await context.new_page()
        jobs: list[JobPosting] = []
        seen_urls: set[str] = set()

        try:
            roles = self.config.get("search", {}).get("roles", ["AI Engineer"])
            locations = self.config.get("search", {}).get("locations", ["United States"])
            location_str = locations[0] if locations else "United States"

            for role in roles:
                logger.info(f"[linkedin] Searching for: {role}")

                # f_TPR=r86400 = past 24 hours
                search_url = (
                    f"https://www.linkedin.com/jobs/search/"
                    f"?keywords={role.replace(' ', '%20')}"
                    f"&location={location_str.replace(' ', '%20')}"
                    f"&f_TPR=r86400"
                    f"&sortBy=R"
                )
                await page.goto(search_url, wait_until="domcontentloaded")
                await self._delay(3, 6)

                # Scroll to load more results
                for _ in range(3):
                    await page.evaluate("window.scrollBy(0, 800)")
                    await self._delay(1, 2)

                # Parse job cards from the list
                card_selectors = [
                    '.jobs-search-results__list-item',
                    '.job-card-container',
                    'li.jobs-search-results-list__list-item',
                    'div.job-card-list',
                    '.scaffold-layout__list-item',
                ]

                cards = []
                for selector in card_selectors:
                    cards = await page.locator(selector).all()
                    if cards:
                        logger.info(f"[linkedin] Found {len(cards)} cards with: {selector}")
                        break

                if not cards:
                    # Fallback: try to find job links
                    links = await page.locator('a[href*="/jobs/view/"]').all()
                    logger.info(f"[linkedin] Fallback: found {len(links)} job links")
                    for link in links[:30]:
                        try:
                            href = await link.get_attribute("href")
                            if not href:
                                continue
                            full_url = href if href.startswith("http") else f"https://www.linkedin.com{href}"
                            full_url = full_url.split("?")[0]
                            if full_url in seen_urls:
                                continue
                            seen_urls.add(full_url)
                            text = await link.inner_text()
                            if not text.strip():
                                continue
                            jobs.append(
                                JobPosting(
                                    title=_clean_title(text),
                                    company="Unknown",
                                    source="linkedin",
                                    url=full_url,
                                    date_found=date.today(),
                                )
                            )
                        except Exception:
                            continue
                    await self._delay(3, 6)
                    continue

                for card in cards[:30]:
                    try:
                        link_el = card.locator('a[href*="/jobs/view/"]').first
                        if not await link_el.count():
                            continue
                        href = await link_el.get_attribute("href")
                        if not href:
                            continue
                        full_url = href if href.startswith("http") else f"https://www.linkedin.com{href}"
                        full_url = full_url.split("?")[0]
                        if full_url in seen_urls:
                            continue
                        seen_urls.add(full_url)

                        # Title
                        title_el = card.locator(
                            '.job-card-list__title, '
                            '.job-card-container__link, '
                            'a[class*="job-card"] strong, '
                            'a.job-card-list__title--link'
                        ).first
                        title = await title_el.inner_text() if await title_el.count() else ""

                        # Company
                        company_el = card.locator(
                            '.artdeco-entity-lockup__subtitle, '
                            '.job-card-container__primary-description, '
                            'span[class*="company"]'
                        ).first
                        company = await company_el.inner_text() if await company_el.count() else "Unknown"

                        # Location
                        loc_el = card.locator(
                            '.artdeco-entity-lockup__caption, '
                            '.job-card-container__metadata-wrapper, '
                            'span[class*="location"]'
                        ).first
                        location = await loc_el.inner_text() if await loc_el.count() else None

                        # Work mode
                        all_text = (await card.inner_text()).lower()
                        work_mode = "unknown"
                        if "remote" in all_text:
                            work_mode = "remote"
                        elif "hybrid" in all_text:
                            work_mode = "hybrid"
                        elif "on-site" in all_text or "onsite" in all_text:
                            work_mode = "onsite"

                        jobs.append(
                            JobPosting(
                                title=_clean_title(title) or "Untitled",
                                company=company.strip(),
                                location=location.strip() if location else None,
                                work_mode=work_mode,
                                source="linkedin",
                                url=full_url,
                                date_found=date.today(),
                            )
                        )
                    except Exception as e:
                        logger.warning(f"[linkedin] Failed to parse card: {e}")
                        continue

                await self._delay(3, 8)

                if len(jobs) >= 30:
                    break

            await self._enrich(context, jobs)

        finally:
            await page.close()

        logger.info(f"[linkedin] Total jobs scraped: {len(jobs)}")
        return jobs

    async def _enrich(self, context: BrowserContext, jobs: list[JobPosting]) -> None:
        """Visit each job's detail page to pull description and posted date."""
        if not jobs:
            return
        page = await context.new_page()
        try:
            for job in jobs:
                try:
                    await page.goto(job.url, wait_until="domcontentloaded", timeout=20000)
                    await self._delay(2, 4)

                    desc_el = page.locator(
                        '#job-details, '
                        '.jobs-description__content, '
                        '[class*="jobs-description"]'
                    ).first
                    description = ""
                    if await desc_el.count():
                        description = (await desc_el.inner_text()).strip()
                    if not description:
                        # Fallback: take a chunk of the main content
                        main = page.locator('main').first
                        if await main.count():
                            description = (await main.inner_text()).strip()
                    job.description = description[:6000]

                    # Posted date appears in the header, e.g. "United States · 35 minutes ago · 65 applicants"
                    header_text = ""
                    header_el = page.locator(
                        '.job-details-jobs-unified-top-card__primary-description-container, '
                        '[class*="top-card"] [class*="primary-description"]'
                    ).first
                    if await header_el.count():
                        header_text = await header_el.inner_text()
                    if not header_text:
                        header_text = description[:500]
                    m = re.search(
                        r"(\d+\s+(?:minute|hour|day|week|month)s?\s+ago|yesterday|just\s+now|today)",
                        header_text,
                        re.I,
                    )
                    if m:
                        parsed = parse_relative_date(m.group(0))
                        if parsed:
                            job.date_posted = parsed
                except Exception as e:
                    logger.warning(f"[linkedin] Enrichment failed for {job.url}: {e}")
        finally:
            await page.close()
