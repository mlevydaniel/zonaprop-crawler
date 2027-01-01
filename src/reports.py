import json
import os
from datetime import date, datetime
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from src.utils import parse_float, parse_int, price_per_m2, usable_address


BA_TZ = ZoneInfo('America/Argentina/Buenos_Aires')


def today_ba() -> date:
    return datetime.now(BA_TZ).date()


def _fmt_price(price, currency) -> str:
    if price is None:
        return 's/d'
    try:
        amount = f'{int(price):,}'.replace(',', '.')
    except (TypeError, ValueError):
        amount = str(price)
    return f'{currency or ""} {amount}'.strip()


def _fmt_number(value) -> str:
    if value is None or value == '':
        return 's/d'
    return str(value)


def _usd_per_m2(item: Dict) -> Optional[int]:
    ppm2 = item.get('price_per_m2')
    if ppm2 is None:
        ppm2 = price_per_m2(item.get('price'), item.get('m2_total') or item.get('total_area'))
    if ppm2 is None:
        return None
    return int(round(float(ppm2)))


def _listing_report_row(item: Dict) -> Dict:
    address = usable_address(item.get('address') or item.get('location_address'))
    price = item.get('price')
    if not isinstance(price, (int, float)):
        price = parse_int(price)
    m2_total = item.get('m2_total')
    if m2_total is None:
        m2_total = parse_float(item.get('total_area'))
    m2_covered = item.get('m2_covered')
    if m2_covered is None:
        m2_covered = parse_float(item.get('covered_area'))
    return {
        'listing_id': item.get('listing_id') or item.get('id'),
        'barrio': item.get('barrio') or item.get('location_area'),
        'address': address,
        'rooms': item.get('rooms'),
        'bedrooms': item.get('bedrooms'),
        'bathrooms': item.get('bathrooms'),
        'm2_total': m2_total,
        'm2_covered': m2_covered,
        'parking_spaces': item.get('parking_spaces'),
        'age': item.get('age'),
        'expenses': item.get('expenses'),
        'price': price,
        'currency': item.get('currency'),
        'price_per_m2': _usd_per_m2({**item, 'price': price, 'm2_total': m2_total}),
        'url': item.get('url'),
        'scraped_at': item.get('scraped_at'),
    }


def build_report_payload(
    report_date: date,
    search_results: List[Dict],
    run_meta: Dict,
) -> Dict:
    """Build the daily report payload with only that day's new listings."""
    searches = []
    for search in search_results or []:
        searches.append({
            'name': search.get('name'),
            'new_listings': [
                _listing_report_row(item) for item in (search.get('new_listings') or [])
            ],
        })
    return {
        'report_date': report_date.isoformat(),
        'generated_at': datetime.now(BA_TZ).isoformat(),
        'timezone': 'America/Argentina/Buenos_Aires',
        'searches': searches,
    }


def render_markdown(payload: Dict) -> str:
    report_date = payload['report_date']
    lines = [
        f'# Zonaprop daily report — {report_date}',
        '',
    ]

    for search in payload.get('searches') or []:
        name = search.get('name')
        new_listings = search.get('new_listings') or []
        lines.extend([f'## Search `{name}`', ''])
        if not new_listings:
            lines.append('No new listings today.')
            lines.append('')
            continue

        lines.append(f'{len(new_listings)} new listing(s).')
        lines.append('')
        for item in new_listings:
            address = item.get('address')
            ppm2 = item.get('price_per_m2')
            currency = item.get('currency') or ''
            lines.extend([
                f"### {item.get('listing_id') or 's/d'} — {item.get('barrio') or 's/d'}",
                '',
                f"- Address: {address}" if address else '- Address: s/d',
                f"- Ambientes: {_fmt_number(item.get('rooms'))}",
                f"- Dormitorios: {_fmt_number(item.get('bedrooms'))}",
                f"- Baños: {_fmt_number(item.get('bathrooms'))}",
                f"- m² total: {_fmt_number(item.get('m2_total'))}",
                f"- m² cubiertos: {_fmt_number(item.get('m2_covered'))}",
                f"- Cochera: {_fmt_number(item.get('parking_spaces'))}",
                f"- Antigüedad: {_fmt_number(item.get('age'))}",
                f"- Expensas: {_fmt_number(item.get('expenses'))}",
                f"- Price: {_fmt_price(item.get('price'), currency)}",
                f"- {currency or 'USD'}/m²: {ppm2 if ppm2 is not None else 's/d'}",
                f"- Link: {item.get('url') or 's/d'}",
                '',
            ])

    return '\n'.join(lines).rstrip() + '\n'


def write_local_report(output_dir: str, report_date: date, markdown: str, payload: Dict) -> Dict[str, str]:
    os.makedirs(output_dir, exist_ok=True)
    md_path = os.path.join(output_dir, f'{report_date.isoformat()}.md')
    json_path = os.path.join(output_dir, f'{report_date.isoformat()}.json')
    with open(md_path, 'w', encoding='utf-8') as handle:
        handle.write(markdown)
    with open(json_path, 'w', encoding='utf-8') as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, default=str)
    return {'markdown': md_path, 'json': json_path}
