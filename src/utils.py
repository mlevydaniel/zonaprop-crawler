import re
from typing import Optional


def clean_price_string(price_str):
    """
    Extract a numeric price from noisy text.

    Handles values such as 'USD 319.000' and
    'venta  319000 Avisarme si baja de precio'.
    """
    if not price_str:
        return None
    text = str(price_str)
    tagged = re.search(r'(?:USD|ARS|\$)\s*([\d\.]+)', text, flags=re.IGNORECASE)
    if tagged:
        digits = tagged.group(1).replace('.', '')
        return digits or None
    # Fall back to the first thousand-separated or plain integer.
    match = re.search(r'\d{1,3}(?:\.\d{3})+|\d+', text)
    if not match:
        return None
    return match.group().replace('.', '')


def get_currency_type(price_str):
    if not price_str:
        return None
    return 'USD' if 'USD' in price_str else 'ARS'


def clean_area_string(area_str):
    if not area_str:
        return None
    return area_str.replace('m²', '').replace('m2', '').strip()


def clean_expenses_string(expenses_str):
    if not expenses_str:
        return None
    cleaned = (
        expenses_str.replace('$', '')
        .replace('.', '')
        .replace('Expensas', '')
        .strip()
    )
    return cleaned or None


def safe_extract(element, selector, attribute=None):
    """
    Safely extract text or attribute value from an element.

    Args:
        element: BeautifulSoup element to search within.
        selector: CSS selector to find the target element.
        attribute: Optional attribute name to extract (e.g., 'href').
    """
    found = element.select_one(selector)
    if not found:
        return None
    if attribute:
        return found.get(attribute)
    return found.get_text(strip=True)


def parse_int(value) -> Optional[int]:
    """Parse the first integer found in a string, ignoring thousand separators."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip()
    if not text:
        return None
    digits = re.sub(r'[^\d]', '', text.replace('.', '').replace(',', ''))
    if not digits:
        match = re.search(r'\d+', text)
        return int(match.group()) if match else None
    try:
        return int(digits)
    except ValueError:
        return None


def parse_float(value) -> Optional[float]:
    """Parse a decimal number from strings such as '99,70' or '113.97'."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    match = re.search(r'\d+(?:[.,]\d+)?', text.replace(' ', ''))
    if not match:
        return None
    number = match.group().replace(',', '.')
    try:
        return float(number)
    except ValueError:
        return None


def parse_feature_number(features, pattern) -> Optional[int]:
    """Extract an integer from a features list using a regex pattern."""
    if not features:
        return None
    for feature in features:
        match = re.search(pattern, feature, flags=re.IGNORECASE)
        if match:
            return parse_int(match.group(1) if match.lastindex else match.group())
    return None


def absolute_https_url(src: Optional[str]) -> Optional[str]:
    """Return a usable absolute https URL for a photo or asset."""
    if not src:
        return None
    src = src.strip()
    if src.startswith('//'):
        return 'https:' + src
    if src.startswith('http://'):
        return 'https://' + src[len('http://'):]
    if src.startswith('https://'):
        return src
    return None


def infer_property_type(url: Optional[str] = None, text: Optional[str] = None) -> Optional[str]:
    """Infer departamentos vs ph from a listing URL or card/detail text."""
    url_l = (url or '').lower()
    if 'veclphin' in url_l or '/ph/' in url_l or url_l.endswith('/ph') or '-ph-' in url_l:
        return 'ph'
    if 'veclapin' in url_l or 'departamento' in url_l:
        return 'departamentos'
    text_l = (text or '').lower()
    if re.search(r'(^|[^a-z])ph([^a-z]|$)', text_l):
        return 'ph'
    if 'departamento' in text_l:
        return 'departamentos'
    return None


def absolute_zonaprop_url(href: Optional[str]) -> Optional[str]:
    if not href:
        return None
    href = href.split('?')[0]
    if href.startswith('http'):
        return href
    if href.startswith('/'):
        return f'https://www.zonaprop.com.ar{href}'
    return f'https://www.zonaprop.com.ar/{href}'


PLACEHOLDER_ADDRESS_MARKERS = (
    'contacta al anunciante',
    'contactá al anunciante',
    'consultar direccion',
    'consultar dirección',
    'direccion no disponible',
    'dirección no disponible',
)

HEADLINE_ADDRESS_MARKERS = (
    'ambiente',
    'ambientes',
    'dormitorio',
    'dormitorios',
    'estrenar',
    'luminoso',
    'luminosos',
    'venta',
    'alquiler',
    'duplex',
    'dúplex',
    'departamento',
)


def _fold_text(value: str) -> str:
    return (
        value.lower()
        .replace('á', 'a')
        .replace('é', 'e')
        .replace('í', 'i')
        .replace('ó', 'o')
        .replace('ú', 'u')
    )


def usable_address(value: Optional[str]) -> Optional[str]:
    """
    Return a street address, or None if the text is a placeholder or headline.

    Zonaprop sometimes puts the listing title in the card address slot, and
    detail pages may show 'Contactá al anunciante' instead of a street.
    """
    if not value:
        return None
    text = ' '.join(str(value).split()).strip(' ,')
    if not text:
        return None
    folded = _fold_text(text)
    if any(marker in folded for marker in PLACEHOLDER_ADDRESS_MARKERS):
        return None
    # A lone room count such as "3 Ambientes" is not a street number.
    has_street_number = bool(re.search(r'\bal\s+\d+\b|\b\d{2,5}\b', folded))
    looks_like_headline = (
        len(text) > 60
        or any(_fold_text(marker) in folded for marker in HEADLINE_ADDRESS_MARKERS)
    )
    if looks_like_headline and not has_street_number:
        return None
    if looks_like_headline and len(text) > 80:
        return None
    return text


def price_per_m2(price, m2_total) -> Optional[float]:
    price_n = parse_int(price) if not isinstance(price, (int, float)) else price
    area_n = parse_float(m2_total) if not isinstance(m2_total, (int, float)) else m2_total
    if not price_n or not area_n:
        return None
    return round(float(price_n) / float(area_n), 2)
