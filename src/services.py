import logging
import os
import random
import time
from typing import Dict, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

PROXY_MODES = ('off', 'fallback', 'always')
BLOCKED_PROXY_RESOURCE_TYPES = {'image', 'media', 'font'}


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


def parse_proxy_url(proxy_url: Optional[str]) -> Optional[Dict[str, str]]:
    """Convert a proxy URL into Playwright proxy settings."""
    if not proxy_url:
        return None
    parsed = urlparse(proxy_url)
    if not parsed.scheme or not parsed.hostname:
        raise ValueError('Proxy URL must include a scheme and host, e.g. http://user:pass@host:port')
    server = f'{parsed.scheme}://{parsed.hostname}'
    if parsed.port:
        server = f'{server}:{parsed.port}'
    settings = {'server': server}
    if parsed.username:
        settings['username'] = parsed.username
    if parsed.password:
        settings['password'] = parsed.password
    return settings


def proxy_log_label(proxy_url: Optional[str]) -> str:
    """Return a log-safe proxy label that never includes credentials."""
    if not proxy_url:
        return 'none'
    parsed = urlparse(proxy_url)
    host = parsed.hostname or 'unknown'
    port = f':{parsed.port}' if parsed.port else ''
    return f'{parsed.scheme}://{host}{port}'


class ScraperService:
    """
    Fetch client with random delays, retries, Cloudflare challenge handling
    and optional residential proxy support.

    Proxy modes:
      - off: never use the proxy
      - fallback: try direct first, retry through the proxy after a challenge/block
      - always: send every request through the proxy
    """

    def __init__(
        self,
        min_delay_seconds: float = 3,
        max_delay_seconds: float = 7,
        request_timeout_ms: int = 45000,
        max_retries: int = 3,
        proxy_mode: str = 'off',
        proxy_url: Optional[str] = None,
    ):
        self.min_delay_seconds = min_delay_seconds
        self.max_delay_seconds = max_delay_seconds
        self.request_timeout_ms = request_timeout_ms
        self.max_retries = max_retries
        self.proxy_mode = (proxy_mode or 'off').strip().lower()
        if self.proxy_mode not in PROXY_MODES:
            raise ValueError(f"proxy mode must be one of {PROXY_MODES}, got {proxy_mode!r}")
        self.proxy_url = proxy_url or None
        self.proxy_settings = parse_proxy_url(self.proxy_url) if self.proxy_url else None
        if self.proxy_mode != 'off' and not self.proxy_settings:
            raise ValueError('ZONAPROP_PROXY_URL is required when proxy mode is fallback or always')

        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._warmed_up = False
        self._using_proxy = self.proxy_mode == 'always'
        self.stats = {
            'requests_attempted': 0,
            'requests_ok': 0,
            'cloudflare_challenges': 0,
            'proxy_requests': 0,
            'proxy_mode': self.proxy_mode,
        }

    def start(self):
        if self._page is not None:
            return

        from playwright.sync_api import sync_playwright

        if not os.environ.get('DISPLAY'):
            logger.warning(
                "DISPLAY is not set. Headed Chromium needs a display; "
                "on a server run with xvfb-run."
            )

        if self._playwright is None:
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

        logger.info(
            "Starting headed Chromium for Zonaprop requests (proxy_mode=%s, proxy=%s)",
            self.proxy_mode,
            proxy_log_label(self.proxy_url) if self._using_proxy else 'direct',
        )
        self._browser = self._playwright.chromium.launch(**launch_kwargs)
        self._open_context(use_proxy=self._using_proxy)
        self._warmed_up = False

    def _open_context(self, use_proxy: bool):
        context_kwargs = {
            'locale': 'es-AR',
            'viewport': {'width': 1366, 'height': 900},
        }
        if use_proxy:
            context_kwargs['proxy'] = self.proxy_settings
        self._context = self._browser.new_context(**context_kwargs)
        if use_proxy:
            self._context.route('**/*', self._block_heavy_resources)
        self._page = self._context.new_page()
        self._using_proxy = use_proxy

    @staticmethod
    def _block_heavy_resources(route):
        if route.request.resource_type in BLOCKED_PROXY_RESOURCE_TYPES:
            route.abort()
        else:
            route.continue_()

    def close(self):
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
        self._warmed_up = False
        self._using_proxy = self.proxy_mode == 'always'

    def restart(self, use_proxy: Optional[bool] = None):
        if use_proxy is None:
            use_proxy = self._using_proxy
        logger.info("Restarting Chromium session (proxy=%s)", 'on' if use_proxy else 'off')
        try:
            if self._context is not None:
                self._context.close()
        except Exception as exc:
            logger.warning(f"Error closing browser context: {exc}")
        try:
            if self._browser is not None:
                self._browser.close()
        except Exception as exc:
            logger.warning(f"Error closing browser: {exc}")
        self._page = None
        self._context = None
        self._browser = None
        self._warmed_up = False
        self._using_proxy = use_proxy
        self.start()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def stats_snapshot(self) -> Dict:
        snapshot = dict(self.stats)
        snapshot['proxy_mode'] = self.proxy_mode
        snapshot['proxy'] = proxy_log_label(self.proxy_url) if self.proxy_mode != 'off' else 'off'
        return snapshot

    def rate_limited_request(self, url, headers=None):
        self.start()
        self.stats['requests_attempted'] += 1

        response = self._fetch_with_retries(url, use_proxy=self.proxy_mode == 'always')
        if response is not None:
            self.stats['requests_ok'] += 1
            return response

        if self.proxy_mode == 'fallback' and self.proxy_settings:
            logger.warning("Direct fetch blocked for %s; retrying through proxy", url)
            self.restart(use_proxy=True)
            self._warmup()
            response = self._fetch_with_retries(url, use_proxy=True)
            self.restart(use_proxy=False)
            if response is not None:
                self.stats['requests_ok'] += 1
                return response

        logger.error(f"Failed to fetch {url}")
        return None

    def _fetch_with_retries(self, url: str, use_proxy: bool):
        last_error = None
        if self._using_proxy != use_proxy:
            self.restart(use_proxy=use_proxy)

        if not self._warmed_up:
            self._warmup()

        for attempt in range(1, self.max_retries + 1):
            delay = random.uniform(self.min_delay_seconds, self.max_delay_seconds)
            time.sleep(delay)
            try:
                via = 'proxy' if use_proxy else 'direct'
                logger.info(
                    f"Sending request to: {url} after {delay:.2f} seconds delay "
                    f"(attempt {attempt}/{self.max_retries}, {via})"
                )
                if use_proxy:
                    self.stats['proxy_requests'] += 1
                self._page.goto(url, wait_until='domcontentloaded', timeout=self.request_timeout_ms)
                html, title = self._wait_for_real_page()

                if self._is_challenge(html, title):
                    last_error = 'Cloudflare challenge page'
                    self.stats['cloudflare_challenges'] += 1
                    logger.warning(f"Cloudflare challenge for {url} on attempt {attempt} ({via})")
                    self.restart(use_proxy=use_proxy)
                    self._warmup()
                    time.sleep(5 * attempt)
                    continue

                logger.info(f"Received response from: {url}")
                return FetchResponse(url=url, text=html, status_code=200)
            except Exception as exc:
                last_error = exc
                logger.error(f"Failed to fetch {url} on attempt {attempt}: {exc}")
                self.restart(use_proxy=use_proxy)
                self._warmup()
                time.sleep(2 * attempt)

        logger.error(f"Failed to fetch {url}: {last_error}")
        return None

    def _warmup(self):
        try:
            logger.info("Warming up session on https://www.zonaprop.com.ar/")
            if self._using_proxy:
                self.stats['proxy_requests'] += 1
            self._page.goto(
                'https://www.zonaprop.com.ar/',
                wait_until='domcontentloaded',
                timeout=self.request_timeout_ms,
            )
            html, title = self._wait_for_real_page(expect_listings=False)
            if self._is_challenge(html, title):
                self.stats['cloudflare_challenges'] += 1
                logger.warning("Cloudflare challenge during homepage warmup")
        except Exception as exc:
            logger.warning(f"Homepage warmup failed: {exc}")
        self._warmed_up = True

    def _wait_for_real_page(self, expect_listings: bool = True):
        deadline = time.time() + 25
        html = ''
        title = ''
        while time.time() < deadline:
            html = self._page.content()
            title = self._page.title() or ''
            if self._has_site_content(html, expect_listings=expect_listings):
                return html, title
            if not self._is_challenge(html, title) and title:
                if 'zonaprop' in title.lower() or not expect_listings:
                    return html, title
            self._page.wait_for_timeout(1500)
        return self._page.content(), self._page.title() or ''

    @staticmethod
    def _has_site_content(html: str, expect_listings: bool = True) -> bool:
        lowered = html.lower()
        if 'posting_card_price' in lowered or 'section-icon-features-property' in lowered:
            return True
        if not expect_listings and 'zonaprop' in lowered and 'challenge-platform' not in lowered:
            return True
        return False

    @staticmethod
    def _is_challenge(html: str, title: str) -> bool:
        if ScraperService._has_site_content(html, expect_listings=True):
            return False
        haystack = f'{title}\n{html[:4000]}'.lower()
        markers = (
            'just a moment',
            'un momento',
            'verificación de seguridad',
            'verificacion de seguridad',
            'cf-turnstile',
            'challenge-platform',
            'cf-mitigated',
        )
        return any(marker in haystack for marker in markers)
