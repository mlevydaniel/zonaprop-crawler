"""Build Zonaprop search URLs from named-search configuration."""

from typing import Optional
from urllib.parse import urlparse, urlunparse


BASE_URL = 'https://www.zonaprop.com.ar'


def build_search_url(search: dict, sort_recent: bool = False) -> str:
    """
    Build a Zonaprop results URL from a search definition.

    If the search already contains a full `url`, that value is used as-is
    (and the recent-publication sort suffix is added when requested).
    Otherwise the URL is assembled from Zonaprop's own filter slugs.
    """
    if search.get('url'):
        url = search['url']
        if sort_recent:
            return with_recent_sort(url)
        return url

    types = search.get('types')
    if not types:
        property_type = search.get('property_type', 'departamentos')
        types = property_type if isinstance(property_type, list) else [property_type]
    # Zonaprop combined slug: departamentos-ph-venta-...
    type_slug = '-'.join(str(item).strip() for item in types if item)
    operation = search.get('operation', 'venta')
    locations = search.get('locations') or []
    parts = [type_slug, operation]
    parts.extend(locations)

    rooms_min = search.get('rooms_min')
    rooms_max = search.get('rooms_max')
    if rooms_min and rooms_max and rooms_min != rooms_max:
        parts.append(f'desde-{rooms_min}-hasta-{rooms_max}-ambientes')
    elif rooms_min and rooms_max and rooms_min == rooms_max:
        suffix = 'ambiente' if int(rooms_min) == 1 else 'ambientes'
        parts.append(f'{rooms_min}-{suffix}')
    elif rooms_min:
        parts.append(f'desde-{rooms_min}-ambientes')
    elif rooms_max:
        parts.append(f'hasta-{rooms_max}-ambientes')

    m2_min = search.get('m2_min')
    m2_max = search.get('m2_max')
    m2_unit = _m2_unit(search)
    if m2_min and m2_max:
        parts.append(f'{m2_min}-{m2_max}-{m2_unit}')
    elif m2_min:
        parts.append(f'mas-{m2_min}-{m2_unit}')
    elif m2_max:
        parts.append(f'menos-{m2_max}-{m2_unit}')

    price_min = search.get('price_min')
    price_max = search.get('price_max')
    currency = search.get('currency', 'dolar')
    if price_min and price_max:
        parts.append(f'{price_min}-{price_max}-{currency}')
    elif price_min:
        parts.append(f'mas-{price_min}-{currency}')
    elif price_max:
        parts.append(f'menos-{price_max}-{currency}')

    if sort_recent:
        parts.append('orden-publicado-descendente')

    return f"{BASE_URL}/{'-'.join(str(p) for p in parts)}.html"


def _m2_unit(search: dict) -> str:
    """Zonaprop surface slug: total m2, or covered m2 (`m2-cubiertos`)."""
    raw = (
        search.get('m2_type')
        or search.get('surface')
        or 'total'
    )
    value = str(raw).strip().lower()
    if value in ('cubiertos', 'cubierta', 'covered', 'm2-cubiertos'):
        return 'm2-cubiertos'
    return 'm2'


def with_recent_sort(url: str) -> str:
    """Return the same search URL sorted by most recent publication."""
    if 'orden-publicado-descendente' in url:
        return url
    if url.endswith('.html'):
        return url[:-5] + '-orden-publicado-descendente.html'
    return url + '-orden-publicado-descendente'


def page_url(start_url: str, page_num: int) -> str:
    """
    Build the URL of a results page.

    Zonaprop pagination is currently rendered with JavaScript and the
    page-number anchors often have no href, so page URLs are constructed
    with the site's `-pagina-N` suffix.
    """
    parsed = urlparse(start_url)
    path = parsed.path
    if path.endswith('.html'):
        path = path[:-5]
    # Drop an existing pagina suffix and any recent-sort suffix stays in place.
    if '-pagina-' in path:
        path = path[:path.rfind('-pagina-')]
    if page_num <= 1:
        new_path = f'{path}.html'
    else:
        new_path = f'{path}-pagina-{page_num}.html'
    return urlunparse(parsed._replace(path=new_path, query='', fragment=''))


def strip_query(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    return url.split('?')[0]
