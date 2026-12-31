import unittest

from bs4 import BeautifulSoup

from src.models import Listing
from src.repositories import ZonapropRepository
from src.url_builder import build_search_url, page_url, with_recent_sort
from src.utils import clean_price_string, parse_int, price_per_m2, usable_address
from datetime import date


SEARCH = {
    'name': 'compra-depto',
    'operation': 'venta',
    'property_type': 'departamentos',
    'locations': ['belgrano', 'colegiales', 'saavedra', 'palermo', 'villa-crespo'],
    'rooms_min': 3,
    'rooms_max': 4,
    'm2_min': 85,
    'm2_max': 120,
    'price_min': 250000,
    'price_max': 360000,
    'currency': 'dolar',
}


class UrlBuilderTests(unittest.TestCase):
    def test_search_url_uses_zonaprop_filters(self):
        url = build_search_url(SEARCH, sort_recent=False)
        self.assertEqual(
            url,
            'https://www.zonaprop.com.ar/departamentos-venta-belgrano-colegiales-saavedra-palermo-villa-crespo-desde-3-hasta-4-ambientes-85-120-m2-250000-360000-dolar.html',
        )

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


if __name__ == '__main__':
    unittest.main()
