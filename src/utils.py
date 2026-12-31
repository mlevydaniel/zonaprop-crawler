import re
from typing import Optional


def clean_price_string(price_str):
    if not price_str:
        return None
    cleaned = (
        price_str.replace('$', '')
        .replace('USD', '')
        .replace('ARS', '')
        .replace('.', '')
        .replace(',', '')
        .strip()
    )
    return cleaned or None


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


def absolute_zonaprop_url(href: Optional[str]) -> Optional[str]:
    if not href:
        return None
    href = href.split('?')[0]
    if href.startswith('http'):
        return href
    if href.startswith('/'):
        return f'https://www.zonaprop.com.ar{href}'
    return f'https://www.zonaprop.com.ar/{href}'


def price_per_m2(price, m2_total) -> Optional[float]:
    price_n = parse_int(price) if not isinstance(price, (int, float)) else price
    area_n = parse_float(m2_total) if not isinstance(m2_total, (int, float)) else m2_total
    if not price_n or not area_n:
        return None
    return round(float(price_n) / float(area_n), 2)
