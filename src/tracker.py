"""Daily tracker: new-listings mode and liveness mode."""

from __future__ import annotations

import logging
import uuid
from datetime import date
from typing import Dict, List, Optional, Set

from src.models import Listing
from src.reports import today_ba
from src.repositories import ZonapropRepository
from src.storage import StorageBackend, listing_to_row, utc_now
from src.url_builder import build_search_url, page_url
from src.utils import parse_int

logger = logging.getLogger(__name__)


class CrawlError(Exception):
    """Raised when a crawl cannot continue (blocked, empty first page, etc.)."""


class Tracker:
    def __init__(
        self,
        repository: ZonapropRepository,
        storage: StorageBackend,
        crawler_config: Optional[dict] = None,
    ):
        self.repository = repository
        self.storage = storage
        self.crawler_config = crawler_config or {}

    def run_search(
        self,
        search: dict,
        mode: str,
        max_pages: Optional[int] = None,
        today: Optional[date] = None,
    ) -> Dict:
        today = today or today_ba()
        result = {
            'name': search['name'],
            'new_listings': [],
            'delisted': [],
            'price_changes': [],
            'new_mode': {},
            'liveness': {},
        }
        if mode in ('new', 'all'):
            result.update(self.run_new_mode(search, max_pages=max_pages, today=today))
        if mode in ('liveness', 'all'):
            liveness = self.run_liveness_mode(search, max_pages=max_pages, today=today)
            result['delisted'] = liveness.get('delisted', [])
            result['price_changes'] = liveness.get('price_changes', [])
            result['liveness'] = liveness.get('liveness', {})
        return result

    def run_new_mode(self, search: dict, max_pages: Optional[int] = None, today: Optional[date] = None) -> Dict:
        """
        Walk results sorted by most recent publication and fetch details only
        for listing IDs that are not already stored.

        When the search sets `published_within`, the URL includes Zonaprop's
        publication-date filter and NEW walks every page of that smaller
        result set. Pagination then stops on an empty page, the last page,
        or the optional `--max-pages` / `new_mode_max_pages` safety cap.

        Without a date filter, pagination still stops when a full page
        contains no unknown PROPERTY cards. A single known ID does not stop
        the crawl, because Zonaprop pins "Super destacado" cards at the top
        even when sorting by date.
        """
        today = today or today_ba()
        search_name = search['name']
        use_date_filter = search.get('published_within') not in (None, '', False)
        start_url = build_search_url(
            search,
            sort_recent=True,
            published_filter=use_date_filter,
        )
        known_ids = self.storage.known_listing_ids(search_name)
        cap = max_pages if max_pages is not None else self.crawler_config.get('new_mode_max_pages')

        logger.info("NEW mode for %s starting at %s", search_name, start_url)
        run_id = str(uuid.uuid4())
        started = utc_now()
        pages_fetched = 0
        new_rows = []
        observations = []
        stop_reason = 'last_page'
        error = None
        success = True

        try:
            page_num = 1
            total_results = None
            page_size = None

            while True:
                if cap is not None and page_num > int(cap):
                    stop_reason = 'max_pages'
                    break

                url = page_url(start_url, page_num)
                listings, meta = self.repository.scrape_page_with_meta(url, enrich_details=False)
                pages_fetched += 1

                if not meta.get('ok'):
                    raise CrawlError(f'Failed to fetch new-listings page {page_num}: {url}')

                card_count = meta.get('card_count', 0)
                if page_num == 1:
                    if card_count == 0:
                        if use_date_filter:
                            stop_reason = 'empty_page'
                            break
                        raise CrawlError(f'First results page had no listing cards: {url}')
                    total_results = meta.get('total_results')
                    page_size = card_count or 1

                unknown = [item for item in listings if item.id not in known_ids]
                logger.info(
                    "NEW mode %s page %s: %s cards, %s unknown",
                    search_name, page_num, card_count, len(unknown),
                )

                for item in unknown:
                    if item.url:
                        details = self.repository.scrape_listing_details(item.url)
                        item.update_details(details)
                    item.search_name = search_name
                    row = listing_to_row(item, search_name, today)
                    new_rows.append(row)
                    observations.append(self._observation(today, item, search_name, 'new'))
                    known_ids.add(item.id)

                if card_count == 0:
                    stop_reason = 'empty_page'
                    break
                if total_results and page_size and page_num * page_size >= total_results:
                    stop_reason = 'last_page'
                    break
                if page_size and card_count < page_size:
                    stop_reason = 'last_page'
                    break
                if not use_date_filter and not unknown:
                    stop_reason = 'page_already_known'
                    break
                page_num += 1

            if new_rows:
                self.storage.upsert_listings(new_rows)
            if observations:
                self.storage.write_observations(observations)
        except Exception as exc:
            success = False
            error = str(exc)
            logger.exception("NEW mode failed for %s", search_name)
            raise
        finally:
            self.storage.write_crawl_run({
                'run_id': run_id,
                'run_date': today.isoformat(),
                'search_name': search_name,
                'mode': 'new',
                'started_at': started.isoformat(),
                'finished_at': utc_now().isoformat(),
                'success': success,
                'pages_expected': None,
                'pages_fetched': pages_fetched,
                'listings_seen': len(new_rows),
                'error': error,
            })

        return {
            'new_listings': new_rows,
            'new_mode': {
                'pages_fetched': pages_fetched,
                'stop_reason': stop_reason,
                'start_url': start_url,
                'new_count': len(new_rows),
            },
        }

    def run_liveness_mode(self, search: dict, max_pages: Optional[int] = None, today: Optional[date] = None) -> Dict:
        """
        Lightweight pass over every results page, collecting listing IDs and
        card prices only. Detail pages are not opened.

        Listings missing from a complete crawl are marked as delisted. If any
        page fails, delisting is skipped so a partial crawl cannot wipe the
        inventory.
        """
        today = today or today_ba()
        search_name = search['name']
        start_url = build_search_url(search, sort_recent=False)
        cap = max_pages or self.crawler_config.get('liveness_max_pages')
        delist_after = int(self.crawler_config.get('delist_after_missing_runs') or 1)

        logger.info("LIVENESS mode for %s starting at %s", search_name, start_url)
        run_id = str(uuid.uuid4())
        started = utc_now()
        pages_fetched = 0
        pages_expected = None
        live_ids: Set[str] = set()
        observations = []
        price_changes = []
        crawl_complete = False
        error = None
        success = False

        try:
            page_num = 1
            total_results = None
            page_size = None
            failed = False

            while True:
                if cap is not None and page_num > int(cap):
                    # A max-pages cap means we did not see the full search.
                    failed = True
                    error = f'liveness stopped at max_pages={cap}'
                    break

                url = page_url(start_url, page_num)
                listings, meta = self.repository.scrape_page_with_meta(url, enrich_details=False)
                pages_fetched += 1

                if not meta.get('ok'):
                    failed = True
                    error = f'Failed to fetch liveness page {page_num}: {url}'
                    break

                if page_num == 1:
                    if meta.get('card_count', 0) == 0:
                        failed = True
                        error = f'First liveness page had no listing cards: {url}'
                        break
                    total_results = meta.get('total_results')
                    page_size = meta.get('card_count') or 1
                    if total_results and page_size:
                        pages_expected = (total_results + page_size - 1) // page_size

                if not listings and meta.get('card_count', 0) == 0:
                    break

                for item in listings:
                    live_ids.add(item.id)
                    observations.append(self._observation(today, item, search_name, 'liveness'))
                    change = self._detect_price_change(search_name, item)
                    if change:
                        price_changes.append(change)

                if total_results and page_size and page_num * page_size >= total_results:
                    break
                if pages_expected and page_num >= pages_expected:
                    break
                page_num += 1

            crawl_complete = (not failed) and pages_fetched > 0
            if cap is not None:
                crawl_complete = False

            if observations:
                self.storage.write_observations(observations)

            # Update stored prices when liveness saw a change.
            price_rows = []
            for change in price_changes:
                existing = self.storage.get_listing(search_name, change['listing_id'])
                if existing:
                    updated = dict(existing)
                    updated['price'] = change['new_price']
                    updated['currency'] = change.get('currency') or existing.get('currency')
                    updated['last_seen'] = utc_now().isoformat()
                    updated['scraped_at'] = utc_now().isoformat()
                    price_rows.append(updated)
            if price_rows:
                self.storage.upsert_listings(price_rows)

            delisted = self.storage.apply_liveness(
                search_name=search_name,
                live_ids=live_ids,
                today=today,
                delist_after_missing_runs=delist_after,
                crawl_complete=crawl_complete,
            )
            success = crawl_complete
            if not crawl_complete and error is None:
                error = 'liveness crawl incomplete'
        except Exception as exc:
            success = False
            crawl_complete = False
            error = str(exc)
            logger.exception("LIVENESS mode failed for %s", search_name)
            raise
        finally:
            self.storage.write_crawl_run({
                'run_id': run_id,
                'run_date': today.isoformat(),
                'search_name': search_name,
                'mode': 'liveness',
                'started_at': started.isoformat(),
                'finished_at': utc_now().isoformat(),
                'success': success,
                'pages_expected': pages_expected,
                'pages_fetched': pages_fetched,
                'listings_seen': len(live_ids),
                'error': error,
            })

        return {
            'delisted': delisted,
            'price_changes': price_changes,
            'liveness': {
                'complete': crawl_complete,
                'pages_fetched': pages_fetched,
                'pages_expected': pages_expected,
                'live_count': len(live_ids),
                'start_url': start_url,
                'error': error,
            },
        }

    def _observation(self, today: date, listing: Listing, search_name: str, mode: str) -> Dict:
        return {
            'observation_date': today.isoformat(),
            'listing_id': str(listing.id),
            'search_name': search_name,
            'live': True,
            'price': parse_int(listing.price),
            'currency': listing.currency,
            'crawl_mode': mode,
            'observed_at': utc_now().isoformat(),
        }

    def _detect_price_change(self, search_name: str, listing: Listing) -> Optional[Dict]:
        existing = self.storage.get_listing(search_name, listing.id)
        if not existing:
            return None
        old_price = parse_int(existing.get('price'))
        new_price = parse_int(listing.price)
        if old_price is None or new_price is None or old_price == new_price:
            return None
        return {
            'listing_id': listing.id,
            'search_name': search_name,
            'old_price': old_price,
            'new_price': new_price,
            'currency': listing.currency or existing.get('currency'),
            'url': listing.url or existing.get('url'),
        }
