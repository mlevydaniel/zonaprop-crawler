import logging
import os
import random
import time

logger = logging.getLogger(__name__)


class FetchResponse:
    """Minimal response object compatible with the original scraper (`content` / `text`)."""

    def __init__(self, url: str, text: str, status_code: int = 200):
        self.url = url
        self.text = text or ''
        self.content = self.text.encode('utf-8', errors='replace')
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code} for {self.url}')


class ScraperService:
    """
    Low-level HTTP client for the scraper with retries and rate limiting.

    The original implementation used `requests`. Zonaprop now sits behind
    Cloudflare, which returns a challenge page to plain HTTP clients and to
    headless browsers. This service therefore fetches pages with headed
    Chromium (Playwright), while keeping the original random delay before
    each request and a small retry loop.

    A display is required. On a server without a monitor, run under `xvfb-run`.
    """

    def __init__(
        self,
        min_delay_seconds: float = 3,
        max_delay_seconds: float = 7,
        request_timeout_ms: int = 45000,
        max_retries: int = 3,
    ):
        self.min_delay_seconds = min_delay_seconds
        self.max_delay_seconds = max_delay_seconds
        self.request_timeout_ms = request_timeout_ms
        self.max_retries = max_retries
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None

    def start(self):
        """Launch Chromium once and reuse the same page for the whole run."""
        if self._page is not None:
            return

        from playwright.sync_api import sync_playwright

        if not os.environ.get('DISPLAY'):
            logger.warning(
                "DISPLAY is not set. Headed Chromium needs a display; "
                "on a server run with xvfb-run."
            )

        self._playwright = sync_playwright().start()
        launch_kwargs = {
            'headless': False,
            'args': [
                '--disable-blink-features=AutomationControlled',
                '--no-sandbox',
                '--disable-dev-shm-usage',
            ],
        }
        chrome_path = os.environ.get('CHROME_PATH')
        if chrome_path:
            launch_kwargs['executable_path'] = chrome_path
        elif os.path.exists('/usr/bin/google-chrome'):
            launch_kwargs['executable_path'] = '/usr/bin/google-chrome'
        elif os.path.exists('/usr/bin/google-chrome-stable'):
            launch_kwargs['executable_path'] = '/usr/bin/google-chrome-stable'

        logger.info("Starting headed Chromium for Zonaprop requests")
        self._browser = self._playwright.chromium.launch(**launch_kwargs)
        self._context = self._browser.new_context(
            locale='es-AR',
            viewport={'width': 1366, 'height': 900},
        )
        self._page = self._context.new_page()

    def close(self):
        """Close the browser and Playwright driver."""
        for closer in (self._context, self._browser):
            try:
                if closer is not None:
                    closer.close()
            except Exception as exc:
                logger.warning(f"Error closing browser resource: {exc}")
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception as exc:
                logger.warning(f"Error stopping Playwright: {exc}")
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def rate_limited_request(self, url, headers=None):
        """
        Fetch a URL after a random delay, retrying on failure.

        Args:
            url: Absolute URL to fetch.
            headers: Kept for compatibility with the original scraper. The
                browser sends its own headers.

        Returns:
            A `FetchResponse` on success, or `None` if the request fails.
        """
        self.start()
        last_error = None

        for attempt in range(1, self.max_retries + 1):
            delay = random.uniform(self.min_delay_seconds, self.max_delay_seconds)
            time.sleep(delay)
            try:
                logger.info(
                    f"Sending request to: {url} after {delay:.2f} seconds delay "
                    f"(attempt {attempt}/{self.max_retries})"
                )
                self._page.goto(url, wait_until='domcontentloaded', timeout=self.request_timeout_ms)
                self._wait_for_content()
                html = self._page.content()
                title = self._page.title() or ''

                if self._is_challenge(html, title):
                    last_error = 'Cloudflare challenge page'
                    logger.warning(f"Cloudflare challenge for {url} on attempt {attempt}")
                    continue

                logger.info(f"Received response from: {url}")
                return FetchResponse(url=url, text=html, status_code=200)
            except Exception as exc:
                last_error = exc
                logger.error(f"Failed to fetch {url} on attempt {attempt}: {exc}")

        logger.error(f"Failed to fetch {url}: {last_error}")
        return None

    def _wait_for_content(self):
        """Wait briefly for listing cards or a detail page to appear."""
        selectors = [
            '[data-qa="POSTING_CARD_PRICE"]',
            '#section-icon-features-property',
            '#article-container',
        ]
        for selector in selectors:
            try:
                self._page.wait_for_selector(selector, timeout=8000)
                return
            except Exception:
                continue

    @staticmethod
    def _is_challenge(html: str, title: str) -> bool:
        if 'POSTING_CARD_PRICE' in html or 'section-icon-features-property' in html:
            return False
        haystack = f'{title}\n{html[:3000]}'.lower()
        return (
            'just a moment' in haystack
            or 'un momento' in haystack
            or 'challenge-platform' in haystack
        )
