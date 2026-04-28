from __future__ import annotations

import logging
from datetime import date

from playwright.async_api import BrowserContext

from app_finder.models import JobPosting
from app_finder.scrapers.base import BaseScraper, parse_relative_date

logger = logging.getLogger(__name__)


class JobrightScraper(BaseScraper):
    name = "jobright"
    login_url = "https://jobright.ai/"
    check_url = "https://jobright.ai/jobs"

    async def _check_logged_in(self, page) -> bool:
        """Check if we're on a protected page (not redirected to login modal/signup)."""
        await page.wait_for_load_state("domcontentloaded")
        url = page.url
        if "login" in url or "signup" in url:
            return False
        # If the SIGN IN button is still present on the page, we're not logged in.
        sign_in = await page.locator('button:has-text("SIGN IN"), a:has-text("SIGN IN")').count()
        return sign_in == 0

    async def _perform_login(self, context: BrowserContext) -> None:
        page = await context.new_page()
        try:
            await page.goto(self.login_url, wait_until="domcontentloaded")
            await self._delay(2, 3)

            # Open the sign-in modal (Ant Design drawer).
            try:
                await page.locator('button:has-text("SIGN IN"), a:has-text("SIGN IN")').first.click(timeout=5000)
            except Exception:
                logger.info("[jobright] SIGN IN trigger not clicked (already open or different layout).")

            # Wait for the modal's email field to appear.
            try:
                await page.wait_for_selector('#basic_email', timeout=15000)
            except Exception:
                logger.warning("[jobright] Sign-in modal did not appear; complete login manually.")

            # Best-effort auto-fill (skipped if credentials missing).
            email = self.credentials.get("email")
            password = self.credentials.get("password")
            if email and password:
                try:
                    await page.locator('#basic_email').fill(email)
                    await self._delay(0.5, 1)
                    await page.locator('#basic_password').fill(password)
                    await self._delay(0.5, 1)
                    submit = page.locator(
                        '.ant-modal button[type="submit"][class*="sign-in-button"], '
                        '.ant-modal button[type="submit"]'
                    ).first
                    await submit.click(timeout=5000)
                    logger.info("[jobright] Submitted credentials.")
                except Exception as e:
                    logger.warning(f"[jobright] Auto-fill failed ({e}); complete login manually.")

            # Wait for the modal to close and the user to land in a logged-in area.
            # Generous timeout for manual 2FA / email verification in headed mode.
            logger.info("[jobright] Waiting for login to complete (manual completion OK)...")
            try:
                await page.wait_for_function(
                    """() => {
                        const modal = document.querySelector('.ant-modal-wrap');
                        const modalOpen = modal && getComputedStyle(modal).display !== 'none';
                        const onLogin = location.pathname.includes('login') || location.pathname.includes('signup');
                        const signInBtn = Array.from(document.querySelectorAll('button, a'))
                            .some(el => (el.textContent || '').trim().toUpperCase() === 'SIGN IN');
                        return !modalOpen && !onLogin && !signInBtn;
                    }""",
                    timeout=300000,
                )
                logger.info("[jobright] Login completed.")
            except Exception as e:
                raise RuntimeError(f"Jobright login did not complete in time: {e}")
        finally:
            await page.close()

    async def _scrape_jobs(self, context: BrowserContext) -> list[JobPosting]:
        page = await context.new_page()
        jobs: list[JobPosting] = []
        seen_urls: set[str] = set()

        try:
            roles = self.config.get("search", {}).get("roles", ["AI Engineer"])

            for role in roles:
                logger.info(f"[jobright] Searching for: {role}")
                search_url = f"https://jobright.ai/jobs?query={role.replace(' ', '+')}"
                await page.goto(search_url, wait_until="domcontentloaded")
                await self._delay(3, 5)

                try:
                    await page.wait_for_selector('div.job-card-flag-classname', timeout=15000)
                except Exception:
                    logger.warning(f"[jobright] No cards appeared for role={role}")
                    continue

                cards = await page.locator('div.job-card-flag-classname').all()
                logger.info(f"[jobright] Found {len(cards)} cards for role={role}")

                for card in cards:
                    try:
                        link_el = card.locator('a[href*="/jobs/info/"]').first
                        if not await link_el.count():
                            continue
                        href = await link_el.get_attribute("href")
                        if not href:
                            continue
                        full_url = href if href.startswith("http") else f"https://jobright.ai{href}"
                        if full_url in seen_urls:
                            continue
                        seen_urls.add(full_url)

                        title_el = card.locator('h2[class*="job-title"]').first
                        title = (await title_el.inner_text()).strip() if await title_el.count() else ""

                        company_el = card.locator('[class*="company-name"]').first
                        company = (await company_el.inner_text()).strip() if await company_el.count() else ""

                        loc_el = card.locator('[class*="job-metadata-item"] span').first
                        location = (await loc_el.inner_text()).strip() if await loc_el.count() else None

                        posted_el = card.locator('[class*="publish-time"]').first
                        posted_raw = (await posted_el.inner_text()).strip() if await posted_el.count() else None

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
                                title=title or "Untitled",
                                company=company or "Unknown",
                                location=location,
                                work_mode=work_mode,
                                source="jobright",
                                url=full_url,
                                date_posted=parse_relative_date(posted_raw),
                                date_found=date.today(),
                            )
                        )
                    except Exception as e:
                        logger.warning(f"[jobright] Failed to parse card: {e}")
                        continue

                await self._delay(2, 4)

                if len(jobs) >= 50:
                    break

            await self._enrich(context, jobs)

        finally:
            await page.close()

        logger.info(f"[jobright] Total jobs scraped: {len(jobs)}")
        return jobs

    async def _enrich(self, context: BrowserContext, jobs: list[JobPosting]) -> None:
        """Visit each job's detail page to pull the real apply URL and description."""
        if not jobs:
            return
        page = await context.new_page()
        try:
            for job in jobs:
                try:
                    await page.goto(job.url, wait_until="domcontentloaded", timeout=20000)
                    await self._delay(2, 4)

                    origin_link = page.locator('a[class*="index_origin"]').first
                    if await origin_link.count():
                        real = await origin_link.get_attribute("href")
                        if real and real.startswith("http"):
                            job.url = real

                    desc_el = page.locator('[class*="jobs-page-main-left"], [class*="job-info-page"]').first
                    if await desc_el.count():
                        text = (await desc_el.inner_text()).strip()
                        job.description = text[:6000]
                except Exception as e:
                    logger.warning(f"[jobright] Enrichment failed for {job.url}: {e}")
        finally:
            await page.close()
