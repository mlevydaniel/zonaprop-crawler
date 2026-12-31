import unittest

from src.services import parse_proxy_url, proxy_log_label
from src.url_builder import build_search_url, page_url, with_recent_sort
from src.utils import clean_price_string, parse_int, price_per_m2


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


class ProxyConfigTests(unittest.TestCase):
    def test_parse_proxy_url_with_auth(self):
        settings = parse_proxy_url('http://alice:secret@proxy.example:8000')
        self.assertEqual(settings['server'], 'http://proxy.example:8000')
        self.assertEqual(settings['username'], 'alice')
        self.assertEqual(settings['password'], 'secret')

    def test_proxy_log_label_hides_credentials(self):
        label = proxy_log_label('http://alice:secret@proxy.example:8000')
        self.assertEqual(label, 'http://proxy.example:8000')
        self.assertNotIn('secret', label)
        self.assertNotIn('alice', label)


if __name__ == '__main__':
    unittest.main()
