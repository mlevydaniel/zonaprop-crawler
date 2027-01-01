import unittest

from bs4 import BeautifulSoup

from src.models import Listing
from src.reports import build_report_payload, render_markdown
from src.repositories import ZonapropRepository
from src.storage import listing_to_row
from src.tracker import Tracker
from src.url_builder import build_search_url, page_url, with_recent_sort
from src.utils import (
    absolute_https_url,
    clean_price_string,
    infer_property_type,
    parse_int,
    price_per_m2,
    usable_address,
)
from datetime import date, datetime


SEARCH = {
    'name': 'compra-depto',
    'operation': 'venta',
    'types': ['departamentos', 'ph'],
    'locations': ['nunez', 'saavedra', 'las-canitas', 'palermo', 'villa-crespo', 'colegiales'],
    'rooms_min': 3,
    'rooms_max': 4,
    'm2_min': 80,
    'm2_max': None,
    'm2_type': 'cubiertos',
    'published_within': 2,
    'price_min': 250000,
    'price_max': 360000,
    'currency': 'dolar',
}


class UrlBuilderTests(unittest.TestCase):
    def test_search_url_uses_zonaprop_filters(self):
        url = build_search_url(SEARCH, sort_recent=False)
        self.assertEqual(
            url,
            'https://www.zonaprop.com.ar/departamentos-ph-venta-nunez-saavedra-las-canitas-palermo-villa-crespo-colegiales-desde-3-hasta-4-ambientes-mas-80-m2-cubiertos-250000-360000-dolar.html',
        )

    def test_surface_max_is_optional(self):
        search = dict(SEARCH)
        search.pop('m2_max')
        url = build_search_url(search, sort_recent=False)
        self.assertIn('-mas-80-m2-cubiertos-', url)
        self.assertNotIn('-120-m2', url)

    def test_total_surface_range_still_works(self):
        search = dict(SEARCH)
        search['m2_type'] = 'total'
        search['m2_min'] = 85
        search['m2_max'] = 120
        url = build_search_url(search, sort_recent=False)
        self.assertIn('-85-120-m2-', url)
        self.assertNotIn('cubiertos', url)

    def test_recent_sort_suffix(self):
        url = build_search_url(SEARCH, sort_recent=True)
        self.assertTrue(url.endswith('-orden-publicado-descendente.html'))

    def test_page_url(self):
        start = build_search_url(SEARCH, sort_recent=True)
        self.assertEqual(page_url(start, 1), start)
        self.assertTrue(page_url(start, 2).endswith('-pagina-2.html'))

    def test_with_recent_sort_is_idempotent(self):
        url = build_search_url(SEARCH, sort_recent=True)
        self.assertEqual(with_recent_sort(url), url)

    def test_single_property_type_still_works(self):
        search = dict(SEARCH)
        search['types'] = ['departamentos']
        url = build_search_url(search, sort_recent=False)
        self.assertTrue(url.startswith('https://www.zonaprop.com.ar/departamentos-venta-'))

    def test_liveness_url_omits_publication_filter(self):
        url = build_search_url(SEARCH, sort_recent=False, published_filter=False)
        self.assertNotIn('publicado-hace-menos-de-2-dias', url)

    def test_new_mode_url_inserts_publication_filter_before_price(self):
        url = build_search_url(SEARCH, sort_recent=True, published_filter=True)
        self.assertEqual(
            url,
            'https://www.zonaprop.com.ar/departamentos-ph-venta-nunez-saavedra-las-canitas-palermo-villa-crespo-colegiales-desde-3-hasta-4-ambientes-mas-80-m2-cubiertos-publicado-hace-menos-de-2-dias-250000-360000-dolar-orden-publicado-descendente.html',
        )

    def test_published_within_one_day_slug(self):
        search = dict(SEARCH)
        search['published_within'] = 1
        url = build_search_url(search, sort_recent=True, published_filter=True)
        self.assertIn('-publicado-hace-menos-de-1-dia-', url)


class UtilsTests(unittest.TestCase):
    def test_clean_price(self):
        self.assertEqual(clean_price_string('USD 319.000'), '319000')
        self.assertEqual(parse_int('319000'), 319000)

    def test_price_per_m2(self):
        self.assertEqual(price_per_m2(319000, 99), 3222.22)

    def test_clean_price_ignores_surrounding_noise(self):
        self.assertEqual(
            clean_price_string('venta  319000 Avisarme si baja de precio'),
            '319000',
        )
        self.assertEqual(clean_price_string('venta USD 120.000'), '120000')
        self.assertEqual(parse_int(clean_price_string('venta  319000 Avisarme si baja de precio')), 319000)


class AddressTests(unittest.TestCase):
    def test_rejects_placeholder_and_headline(self):
        self.assertIsNone(usable_address('Contactá al anunciante'))
        self.assertIsNone(usable_address('Contacta al anunciante'))
        self.assertIsNone(
            usable_address('Dúplex a Estrenar con Terraza Propia – 3 Ambientes Luminosos en Palermo Soho')
        )

    def test_keeps_real_street_addresses(self):
        self.assertEqual(usable_address('Salguero al 3000'), 'Salguero al 3000')
        self.assertEqual(usable_address('Av. Cramer 2400'), 'Av. Cramer 2400')

    def test_detail_placeholder_does_not_overwrite_card_address(self):
        listing = Listing(
            id='61069237',
            date=date.today(),
            price='319000',
            currency='USD',
            location_address='Salguero al 3000',
        )
        listing.update_details({'location_address': 'Contactá al anunciante'})
        self.assertEqual(listing.location_address, 'Salguero al 3000')

    def test_detail_address_fills_missing_card_address(self):
        listing = Listing(
            id='61069341',
            date=date.today(),
            price='350000',
            currency='USD',
            location_address=None,
        )
        listing.update_details({'location_address': 'Honduras 5600'})
        self.assertEqual(listing.location_address, 'Honduras 5600')

    def test_card_headline_is_not_stored_as_address(self):
        html = '''
        <div data-id="61069341" data-posting-type="PROPERTY"
             data-to-posting="/propiedades/clasificado/example-61069341.html">
          <h2 data-qa="POSTING_CARD_PRICE">USD 350.000</h2>
          <h4 class="postingLocations-module__location-address">
            Dúplex a Estrenar con Terraza Propia – 3 Ambientes Luminosos en Palermo Soho
          </h4>
          <h4 data-qa="POSTING_CARD_LOCATION">Palermo Soho, Palermo</h4>
        </div>
        '''
        card = BeautifulSoup(html, 'html.parser').select_one('[data-id]')
        repo = ZonapropRepository(scraper_service=None)
        listing = repo.parse_listing_card(card)
        self.assertIsNone(listing.location_address)
        self.assertEqual(listing.location_area, 'Palermo Soho, Palermo')

    def test_detail_parser_ignores_contact_placeholder_h4(self):
        html = '''
        <html><body>
          <h1>Departamento en venta</h1>
          <h4>Contactá al anunciante</h4>
          <div class="section-location-property">Contactá al anunciante</div>
          <div class="price-value">venta  319000 Avisarme si baja de precio</div>
        </body></html>
        '''
        soup = BeautifulSoup(html, 'html.parser')
        repo = ZonapropRepository(scraper_service=None)
        details = repo._extract_detail_metadata(soup)
        self.assertNotIn('location_address', details)
        self.assertEqual(details.get('price'), '319000')

    def test_card_stores_https_cover_photo_and_property_type(self):
        html = '''
        <div data-id="61069237" data-posting-type="PROPERTY"
             data-to-posting="/propiedades/clasificado/veclapin-departamento-3-ambientes-61069237.html">
          <img src="https://imgar.zonapropcdn.com/avisos/1/00/61/06/92/37/360x266/2101577701.jpg?isFirstImage=true"/>
          <h2 data-qa="POSTING_CARD_PRICE">USD 319.000</h2>
          <h4 class="postingLocations-module__location-address">Salguero al 3000</h4>
        </div>
        '''
        card = BeautifulSoup(html, 'html.parser').select_one('[data-id]')
        listing = ZonapropRepository(scraper_service=None).parse_listing_card(card)
        self.assertEqual(
            listing.photo_url,
            'https://imgar.zonapropcdn.com/avisos/1/00/61/06/92/37/360x266/2101577701.jpg?isFirstImage=true',
        )
        self.assertEqual(listing.property_type, 'departamentos')

    def test_ph_listing_url_is_classified_as_ph(self):
        self.assertEqual(
            infer_property_type('https://www.zonaprop.com.ar/propiedades/clasificado/veclphin-ph-en-venta-60791890.html'),
            'ph',
        )
        self.assertEqual(absolute_https_url('//imgar.zonapropcdn.com/avisos/x.jpg'), 'https://imgar.zonapropcdn.com/avisos/x.jpg')


class ReportTests(unittest.TestCase):
    def test_report_lists_only_new_listings(self):
        payload = build_report_payload(
            date(2026, 12, 31),
            [{
                'name': 'compra-depto',
                'new_listings': [{
                    'listing_id': '61069237',
                    'barrio': 'Palermo, Capital Federal',
                    'address': 'Salguero al 3000',
                    'rooms': 3,
                    'bedrooms': 2,
                    'bathrooms': 2,
                    'm2_total': 99,
                    'm2_covered': 90,
                    'parking_spaces': 1,
                    'age': 20,
                    'expenses': 378000,
                    'price': 319000,
                    'currency': 'USD',
                    'url': 'https://www.zonaprop.com.ar/example-61069237.html',
                }],
                'delisted': [{'listing_id': '1'}],
                'price_changes': [{'listing_id': '2'}],
            }],
            {'mode': 'all', 'dry_run': True, 'success': True},
        )
        markdown = render_markdown(payload)
        self.assertIn('Salguero al 3000', markdown)
        self.assertIn('USD/m²: 3222', markdown)
        self.assertIn('https://www.zonaprop.com.ar/example-61069237.html', markdown)
        self.assertNotIn('Delisted today', markdown)
        self.assertNotIn('Price changes', markdown)
        self.assertNotIn('Dry run', markdown)
        self.assertNotIn('Liveness crawl', markdown)
        self.assertEqual(list(payload['searches'][0].keys()), ['name', 'new_listings'])
        self.assertNotIn('run', payload)

    def test_report_says_when_there_are_no_new_listings(self):
        payload = build_report_payload(
            date(2026, 12, 31),
            [{'name': 'compra-depto', 'new_listings': []}],
            {},
        )
        markdown = render_markdown(payload)
        self.assertIn('No new listings today.', markdown)
        self.assertEqual(markdown.count('No new listings today.'), 1)

    def test_report_omits_placeholder_address(self):
        payload = build_report_payload(
            date(2026, 12, 31),
            [{'name': 'compra-depto', 'new_listings': [{
                'listing_id': '1',
                'address': 'Contactá al anunciante',
                'price': 300000,
                'currency': 'USD',
                'm2_total': 100,
            }]}],
            {},
        )
        self.assertIsNone(payload['searches'][0]['new_listings'][0]['address'])
        self.assertIn('Address: s/d', render_markdown(payload))


def _listing(listing_id):
    return Listing(
        id=str(listing_id),
        date=date.today(),
        price='300000',
        currency='USD',
        url=f'https://www.zonaprop.com.ar/example-{listing_id}.html',
    )


class FakeRepository:
    def __init__(self, pages):
        self.pages = pages
        self.fetched = []
        self.detail_ids = []

    def scrape_page_with_meta(self, url, enrich_details=False):
        self.fetched.append(url)
        page_num = 1
        if '-pagina-' in url:
            page_num = int(url.rsplit('-pagina-', 1)[1].split('.', 1)[0])
        if page_num > len(self.pages):
            return [], {'ok': True, 'card_count': 0, 'total_results': None}
        listings, total = self.pages[page_num - 1]
        return list(listings), {
            'ok': True,
            'card_count': len(listings),
            'total_results': total,
        }

    def scrape_listing_details(self, url):
        self.detail_ids.append(url)
        return {}


class FakeStorage:
    def __init__(self, known=None):
        self.known = set(known or [])
        self.saved = []
        self.observations = []
        self.runs = []

    def known_listing_ids(self, search_name):
        return set(self.known)

    def upsert_listings(self, rows):
        self.saved.extend(rows)
        for row in rows:
            self.known.add(row['listing_id'])

    def write_observations(self, rows):
        self.observations.extend(rows)

    def write_crawl_run(self, row):
        self.runs.append(row)

    def get_listing(self, search_name, listing_id):
        return None


class NewModePaginationTests(unittest.TestCase):
    def test_date_filter_walks_known_pages_until_last_page(self):
        pages = [
            ([_listing('1'), _listing('2')], 3),
            ([_listing('3')], 3),
        ]
        repo = FakeRepository(pages)
        storage = FakeStorage(known={'1', '2'})
        tracker = Tracker(repo, storage, {'new_mode_max_pages': 10})
        result = tracker.run_new_mode(SEARCH, today=date(2027, 1, 1))

        self.assertEqual(len(repo.fetched), 2)
        self.assertIn('publicado-hace-menos-de-2-dias', repo.fetched[0])
        self.assertEqual(result['new_mode']['stop_reason'], 'last_page')
        self.assertEqual([row['listing_id'] for row in result['new_listings']], ['3'])
        self.assertEqual(repo.detail_ids, ['https://www.zonaprop.com.ar/example-3.html'])

    def test_date_filter_stops_on_empty_page(self):
        pages = [
            ([_listing('1'), _listing('2')], None),
            ([], None),
        ]
        repo = FakeRepository(pages)
        tracker = Tracker(repo, FakeStorage(), {'new_mode_max_pages': 10})
        result = tracker.run_new_mode(SEARCH, today=date(2027, 1, 1))
        self.assertEqual(len(repo.fetched), 2)
        self.assertEqual(result['new_mode']['stop_reason'], 'empty_page')

    def test_date_filter_respects_max_pages_cap(self):
        pages = [
            ([_listing('1'), _listing('2')], 30),
            ([_listing('3'), _listing('4')], 30),
            ([_listing('5'), _listing('6')], 30),
        ]
        repo = FakeRepository(pages)
        tracker = Tracker(repo, FakeStorage(), {'new_mode_max_pages': 10})
        result = tracker.run_new_mode(SEARCH, max_pages=2, today=date(2027, 1, 1))
        self.assertEqual(len(repo.fetched), 2)
        self.assertEqual(result['new_mode']['stop_reason'], 'max_pages')
        self.assertEqual(len(result['new_listings']), 4)

    def test_empty_first_page_is_ok_with_date_filter(self):
        repo = FakeRepository([([], 0)])
        tracker = Tracker(repo, FakeStorage(), {'new_mode_max_pages': 10})
        result = tracker.run_new_mode(SEARCH, today=date(2027, 1, 1))
        self.assertEqual(result['new_listings'], [])
        self.assertEqual(result['new_mode']['stop_reason'], 'empty_page')


class TimestampTests(unittest.TestCase):
    def test_listing_row_stores_utc_scraped_at(self):
        listing = Listing(
            id='61069237',
            date=date.today(),
            price='319000',
            currency='USD',
            total_area='99',
            location_address='Salguero al 3000',
        )
        row = listing_to_row(listing, 'compra-depto', date.today())
        self.assertIn('T', row['scraped_at'])
        self.assertEqual(row['scraped_at'], row['first_seen'])
        self.assertEqual(row['scraped_at'], row['last_seen'])
        parsed = datetime.fromisoformat(row['scraped_at'])
        self.assertIsNotNone(parsed.tzinfo)


if __name__ == '__main__':
    unittest.main()
