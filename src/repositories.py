from abc import ABC, abstractmethod
from src.services import ScraperService
from typing import Dict, List, Optional, Tuple

import logging
import re
import json
from bs4 import BeautifulSoup
from src.models import Listing
from datetime import date
from src.url_builder import page_url
from src.utils import (
    safe_extract,
    clean_price_string,
    clean_expenses_string,
    get_currency_type,
    parse_feature_number,
    parse_int,
    absolute_zonaprop_url,
    absolute_https_url,
    infer_property_type,
    usable_address,
)


logger = logging.getLogger(__name__)

BASE_URL = 'https://www.zonaprop.com.ar'


class ListingRepository(ABC):
    @abstractmethod
    def get_all_page_urls(self, start_url: str, max_pages: Optional[int] = None) -> List[str]:
        pass

    @abstractmethod
    def scrape_page(self, url):
        pass

    @abstractmethod
    def scrape_listing_details(self, url):
        pass


class ZonapropRepository(ListingRepository):
    """
    `ListingRepository` implementation for Zonaprop.

    Encapsulates all Zonaprop-specific URL discovery and HTML parsing
    required to build `Listing` objects from search result and detail pages.
    """

    def __init__(self, scraper_service: ScraperService, skip_developments: bool = True):
        self.scraper_service = scraper_service
        self.skip_developments = skip_developments

    def fetch_soup(self, url: str) -> Optional[BeautifulSoup]:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        }
        response = self.scraper_service.rate_limited_request(url, headers)
        if not response:
            logger.error(f"Failed to get response from {url}")
            return None
        return BeautifulSoup(response.content, 'html.parser')

    def parse_total_results(self, soup: BeautifulSoup) -> Optional[int]:
        heading = soup.find('h1')
        text = heading.get_text(' ', strip=True) if heading else soup.get_text(' ', strip=True)[:300]
        match = re.search(r'([\d\.]+)\s+Departamentos', text, flags=re.IGNORECASE)
        if not match:
            match = re.search(r'([\d\.]+)\s+\w+', text)
        if not match:
            return None
        return parse_int(match.group(1))

    def listing_cards(self, soup: BeautifulSoup) -> List:
        cards = soup.select('[data-id][data-posting-type]')
        if cards:
            return cards
        # Fallback to the original card class if the current layout changes back.
        return soup.find_all('div', class_='PostingCardLayout-sc-i1odl-0')

    def get_all_page_urls(self, start_url: str, max_pages: Optional[int] = None) -> List[str]:
        """
        Discover pagination URLs starting from the given Zonaprop URL.

        The current Zonaprop pagination controls are rendered without hrefs,
        so this method reads the total result count from the first page and
        builds `-pagina-N` URLs. It no longer fetches every page twice.

        Args:
            start_url: URL of the first Zonaprop results page.
            max_pages: Optional maximum number of pages to include.

        Returns:
            List of strings with absolute URLs for each discovered page.
        """
        logger.info(f"Getting page URLs starting from: {start_url}")
        soup = self.fetch_soup(start_url)
        if soup is None:
            return [start_url]

        cards = self.listing_cards(soup)
        page_size = max(len(cards), 1)
        total = self.parse_total_results(soup)
        if total:
            page_count = (total + page_size - 1) // page_size
        else:
            page_count = 1
            # If the total is unknown, keep following constructed pages until empty.
            page_count = max_pages or 1

        if max_pages is not None:
            page_count = min(page_count, max_pages)

        page_urls = [page_url(start_url, n) for n in range(1, page_count + 1)]
        logger.info(f"Found a total of {len(page_urls)} pages (total results={total})")
        return page_urls

    def scrape_page(self, url, enrich_details: bool = True) -> List[Listing]:
        """
        Scrape listing cards from a single Zonaprop results page.

        Args:
            url: Absolute URL of the Zonaprop results page.
            enrich_details: If True, fetch each detail page (original behaviour).
                If False, keep only the card summary (used by liveness mode).

        Returns:
            List of `Listing` instances.
        """
        listings, _meta = self.scrape_page_with_meta(url, enrich_details=enrich_details)
        return listings

    def scrape_page_with_meta(self, url, enrich_details: bool = True) -> Tuple[List[Listing], Dict]:
        """Scrape a results page and return listings plus pagination metadata."""
        logger.info(f"Scraping page: {url}")
        soup = self.fetch_soup(url)
        meta = {
            'url': url,
            'ok': soup is not None,
            'total_results': None,
            'card_count': 0,
            'skipped_developments': 0,
        }
        if soup is None:
            return [], meta

        meta['total_results'] = self.parse_total_results(soup)
        cards = self.listing_cards(soup)
        meta['card_count'] = len(cards)
        logger.info(f"Found {len(cards)} listings on this page")

        listings = []
        for index, card in enumerate(cards, start=1):
            logger.info(f"Processing listing {index} of {len(cards)}")
            try:
                item = self.parse_listing_card(card)
                if item is None:
                    meta['skipped_developments'] += 1
                    continue

                if enrich_details and item.url:
                    logger.info(f"Scraping detailed information for listing: {item.url}")
                    detailed_info = self.scrape_listing_details(item.url)
                    item.update_details(detailed_info)

                listings.append(item)
                logger.info(f"Successfully processed listing {index} with ID {item.id}")
            except Exception as e:
                logger.error(f"Error parsing listing {index}: {e}")

        return listings, meta

    def parse_listing_card(self, card) -> Optional[Listing]:
        """Build a Listing from a search-result card without opening the detail page."""
        posting_type = card.get('data-posting-type') or 'PROPERTY'
        if self.skip_developments and posting_type == 'DEVELOPMENT':
            logger.info(f"Skipping development card {card.get('data-id')}")
            return None

        listing_url = absolute_zonaprop_url(
            card.get('data-to-posting') or safe_extract(card, 'a', 'href')
        )
        listing_id = card.get('data-id')
        if not listing_id and listing_url:
            id_match = re.search(r'-(\d+)\.html$', listing_url)
            listing_id = id_match.group(1) if id_match else None
        if not listing_id:
            raise ValueError('Listing card has no id')

        price_text = safe_extract(card, '[data-qa="POSTING_CARD_PRICE"]')
        features = [
            span.get_text(strip=True)
            for span in card.select('[data-qa="POSTING_CARD_FEATURES"] span')
        ]
        if not features:
            features = [
                span.text.strip()
                for span in card.select('h3.PostingMainFeaturesBlock-sc-1uhtbxc-0 span')
            ]

        photo = None
        img = card.select_one(
            'img[src*="zonapropcdn"], img[data-src*="zonapropcdn"], img[src^="http"], img[data-src^="http"]'
        )
        if img:
            photo = absolute_https_url(img.get('src') or img.get('data-src') or img.get('data-lazy'))

        description = safe_extract(card, '[data-qa="POSTING_CARD_DESCRIPTION"]')
        title = None
        title_link = card.select_one('[data-qa="POSTING_CARD_DESCRIPTION"] a, a')
        if title_link:
            title = title_link.get('title') or None

        publication_label = None
        card_text = card.get_text(' ', strip=True)
        label_match = re.search(
            r'Publicado(?:\s+desde)?\s+(hoy|ayer|hace\s+\d+\s+d[ií]as?)',
            card_text,
            flags=re.IGNORECASE,
        )
        if label_match:
            publication_label = label_match.group(0)

        item = Listing(
            id=str(listing_id),
            date=date.today(),
            price=clean_price_string(price_text) if price_text else None,
            currency=get_currency_type(price_text) if price_text else None,
            expenses=clean_expenses_string(safe_extract(card, '[data-qa="expensas"]')),
            location_address=usable_address(
                safe_extract(card, 'div.postingAddress')
                or safe_extract(card, '[class*="location-address"]')
            ),
            location_area=(
                safe_extract(card, '[data-qa="POSTING_CARD_LOCATION"]')
            ),
            features=features,
            description=description,
            url=listing_url,
            title=title,
            photo_url=photo,
            publication_label=publication_label,
            posting_type=posting_type,
            property_type=infer_property_type(listing_url, card.get_text(' ', strip=True)),
            total_area=str(parse_feature_number(features, r'([\d\.,]+)\s*m')) if parse_feature_number(features, r'([\d\.,]+)\s*m') else None,
            rooms=str(parse_feature_number(features, r'(\d+)\s*amb')) if parse_feature_number(features, r'(\d+)\s*amb') else None,
            bedrooms=str(parse_feature_number(features, r'(\d+)\s*dorm')) if parse_feature_number(features, r'(\d+)\s*dorm') else None,
            bathrooms=str(parse_feature_number(features, r'(\d+)\s*baño')) if parse_feature_number(features, r'(\d+)\s*baño') else None,
            parking_spaces=str(parse_feature_number(features, r'(\d+)\s*coch')) if parse_feature_number(features, r'(\d+)\s*coch') else None,
        )
        return item

    def scrape_listing_details(self, url):
        """
        Scrape additional feature and publisher information for a listing.

        This fetches the individual listing detail page to extract structured data.

        Args:
            url: Absolute URL of the listing detail page.

        Returns:
            Dictionary with extra attributes to update a `Listing`.
        """
        logger.info(f"Scraping detailed listing from: {url}")

        soup = self.fetch_soup(url)
        if soup is None:
            logger.warning(f"No response received for listing: {url}")
            return {}

        details = {}
        details.update(self._extract_feature_information(soup))
        details.update(self._extract_publisher_information(soup))
        details.update(self._extract_detail_metadata(soup))

        logger.info(f"Finished scraping details for listing: {url}")
        return details

    def _extract_feature_information(self, soup):
        """
        Extract structured feature information from a listing detail page.

        Args:
            soup: BeautifulSoup instance of the listing detail HTML.

        Returns:
            Dictionary mapping feature names to values.
        """
        details = {}
        feature_section = soup.find('ul', id='section-icon-features-property')
        if feature_section:
            logger.info("Found feature section in the listing page")
            icon_to_attr = {
                'icon-stotal': 'total_area',
                'icon-scubierta': 'covered_area',
                'icon-ambiente': 'rooms',
                'icon-bano': 'bathrooms',
                'icon-cochera': 'parking_spaces',
                'icon-dormitorio': 'bedrooms',
                'icon-antiguedad': 'age'
            }

            for icon_class, attr_name in icon_to_attr.items():
                element = feature_section.find('i', class_=icon_class)
                if element and element.parent:
                    value = element.parent.get_text(strip=True)
                    numeric_value = re.search(r'\d+', value)
                    if numeric_value:
                        details[attr_name] = numeric_value.group()
                        logger.info(f"Extracted {attr_name}: {details[attr_name]}")
                    else:
                        logger.warning(f"Could not extract numeric value for {attr_name}")
                else:
                    logger.warning(f"Could not find element for {attr_name}")
        else:
            logger.warning("Could not find feature section in the listing page")

        return details

    def _extract_publisher_information(self, soup):
        """
        Extract publisher metadata embedded in inline JavaScript.

        Args:
            soup: BeautifulSoup instance of the listing detail HTML.

        Returns:
            Dictionary with publisher-related fields.
        """
        details = {}
        script_tags = soup.find_all('script')

        for script in script_tags:
            script_text = script.string or script.get_text() or ''
            if "'publisher':" in script_text or '"publisher":' in script_text:
                match = re.search(r"['\"]publisher['\"]\s*:\s*(\{.*?\})", script_text, flags=re.DOTALL)
                if match:
                    publisher_json = match.group(1)
                    publisher_json = publisher_json.replace("'", '"')
                    publisher_json = re.sub(r'\bfalse\b', 'false', publisher_json)
                    publisher_json = re.sub(r'\btrue\b', 'true', publisher_json)
                    publisher_json = re.sub(r'\s+', ' ', publisher_json)
                    try:
                        publisher_data = json.loads(publisher_json)
                        details['publisher_name'] = publisher_data.get('name')
                        details['publisher_id'] = publisher_data.get('publisherId') or publisher_data.get('id')
                        publisher_url = publisher_data.get('url')
                        details['publisher_url'] = absolute_zonaprop_url(publisher_url) if publisher_url else None
                        logger.info(f"Extracted publisher data: {publisher_data}")
                        break
                    except json.JSONDecodeError:
                        logger.error("Error decoding publisher JSON")
                else:
                    logger.warning("Could not find publisher data in script")

        if 'publisher_name' not in details:
            logger.warning("Could not find script with publisher data")

        return details

    def _extract_detail_metadata(self, soup):
        """Extract title, description, photo, address and publication date from a detail page."""
        details = {}
        html = str(soup)

        h1 = soup.find('h1')
        if h1:
            details['title'] = h1.get_text(' ', strip=True)

        description = soup.find(id='reactDescription') or soup.find(id='longDescription')
        if description:
            details['description'] = description.get_text('\n', strip=True)

        location = soup.select_one('.section-location-property, #map-section h4')
        if location:
            location_text = location.get_text(' ', strip=True)
            address = usable_address(location_text.split(',')[0] if location_text else None)
            if address:
                details['location_address'] = address
            if location_text and ',' in location_text:
                area = location_text.split(',', 1)[1].strip()
                if area and 'contact' not in area.lower():
                    details['location_area'] = area

        img = soup.select_one('img[src*="zonapropcdn.com/avisos"], img[data-src*="zonapropcdn.com/avisos"]')
        if img:
            photo = absolute_https_url(img.get('src') or img.get('data-src'))
            if photo:
                details['photo_url'] = photo
        inferred = infer_property_type(None, (soup.find('h1').get_text(' ', strip=True) if soup.find('h1') else None))
        if inferred:
            details['property_type'] = inferred

        date_match = re.search(r"'publicationDateFormatted'\s*:\s*'([^']+)'", html)
        if date_match:
            details['publication_date'] = date_match.group(1)

        label_match = re.search(r"const antiquity\s*=\s*'([^']+)'", html)
        if label_match:
            details['publication_label'] = label_match.group(1)

        price_block = soup.select_one('.price-value, .price-items, [data-qa="POSTING_CARD_PRICE"]')
        if price_block:
            price_text = price_block.get_text(' ', strip=True)
            cleaned = clean_price_string(price_text)
            if cleaned:
                details['price'] = cleaned
                details['currency'] = get_currency_type(price_text)

        expenses_match = re.search(r"'expenses'\s*:\s*'(\d+)'", html)
        if expenses_match:
            details['expenses'] = expenses_match.group(1)

        return details
