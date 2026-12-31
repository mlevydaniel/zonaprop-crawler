import json
import os
from datetime import date, datetime
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from src.utils import parse_int, price_per_m2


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


def _days_on_market(row: Dict, today: date) -> Optional[int]:
    first_seen = row.get('first_seen')
    if not first_seen:
        return None
    if hasattr(first_seen, 'isoformat'):
        start = first_seen
    else:
        start = date.fromisoformat(str(first_seen)[:10])
    end_raw = row.get('delisted_date') or today
    if hasattr(end_raw, 'isoformat') and not isinstance(end_raw, str):
        end = end_raw
    else:
        end = date.fromisoformat(str(end_raw)[:10])
    return (end - start).days


def build_report_payload(
    report_date: date,
    search_results: List[Dict],
    run_meta: Dict,
) -> Dict:
    return {
        'report_date': report_date.isoformat(),
        'generated_at': datetime.now(BA_TZ).isoformat(),
        'timezone': 'America/Argentina/Buenos_Aires',
        'run': run_meta,
        'searches': search_results,
    }


def render_markdown(payload: Dict) -> str:
    report_date = payload['report_date']
    lines = [
        f'# Zonaprop daily report — {report_date}',
        '',
        f"Generated at {payload.get('generated_at')} ({payload.get('timezone')}).",
        '',
    ]

    run = payload.get('run') or {}
    lines.extend([
        '## Run',
        '',
        f"- Mode: `{run.get('mode')}`",
        f"- Dry run: `{run.get('dry_run')}`",
        f"- Success: `{run.get('success')}`",
    ])
    fetch = run.get('fetch') or {}
    if fetch:
        lines.extend([
            f"- Proxy mode: `{fetch.get('proxy_mode', 'off')}`",
            f"- Cloudflare challenges hit: {fetch.get('cloudflare_challenges', 0)}",
            f"- Requests that used the proxy: {fetch.get('proxy_requests', 0)}",
            f"- Successful fetches: {fetch.get('requests_ok', 0)} / {fetch.get('requests_attempted', 0)}",
        ])
    lines.append('')

    for search in payload.get('searches') or []:
        name = search.get('name')
        lines.extend([f'## Search `{name}`', ''])

        new_listings = search.get('new_listings') or []
        lines.append(f'### New listings ({len(new_listings)})')
        lines.append('')
        if not new_listings:
            lines.append('No new listings today.')
            lines.append('')
        else:
            lines.append('| ID | Barrio | Price | m² | USD/m² | Amb. | Link |')
            lines.append('| --- | --- | --- | --- | --- | --- | --- |')
            for item in new_listings:
                ppm2 = item.get('price_per_m2')
                if ppm2 is None:
                    ppm2 = price_per_m2(item.get('price'), item.get('m2_total') or item.get('total_area'))
                lines.append(
                    '| {id} | {barrio} | {price} | {m2} | {ppm2} | {rooms} | {url} |'.format(
                        id=item.get('listing_id') or item.get('id'),
                        barrio=item.get('barrio') or item.get('location_area') or '',
                        price=_fmt_price(item.get('price'), item.get('currency')),
                        m2=item.get('m2_total') or item.get('total_area') or '',
                        ppm2=ppm2 if ppm2 is not None else '',
                        rooms=item.get('rooms') or '',
                        url=item.get('url') or '',
                    )
                )
            lines.append('')

        delisted = search.get('delisted') or []
        lines.append(f'### Delisted today ({len(delisted)})')
        lines.append('')
        if not delisted:
            lines.append('No listings were marked as delisted today.')
            lines.append('')
        else:
            lines.append('| ID | Barrio | Price | Days on market | Link |')
            lines.append('| --- | --- | --- | --- | --- |')
            for item in delisted:
                days = item.get('days_on_market')
                if days is None:
                    days = _days_on_market(item, date.fromisoformat(report_date))
                lines.append(
                    '| {id} | {barrio} | {price} | {days} | {url} |'.format(
                        id=item.get('listing_id') or item.get('id'),
                        barrio=item.get('barrio') or '',
                        price=_fmt_price(item.get('price'), item.get('currency')),
                        days=days if days is not None else '',
                        url=item.get('url') or '',
                    )
                )
            lines.append('')

        changes = search.get('price_changes') or []
        lines.append(f'### Price changes ({len(changes)})')
        lines.append('')
        if not changes:
            lines.append('No price changes detected.')
            lines.append('')
        else:
            lines.append('| ID | Old price | New price | Link |')
            lines.append('| --- | --- | --- | --- |')
            for item in changes:
                lines.append(
                    '| {id} | {old} | {new} | {url} |'.format(
                        id=item.get('listing_id'),
                        old=_fmt_price(item.get('old_price'), item.get('currency')),
                        new=_fmt_price(item.get('new_price'), item.get('currency')),
                        url=item.get('url') or '',
                    )
                )
            lines.append('')

        liveness = search.get('liveness') or {}
        if liveness:
            lines.extend([
                '### Liveness crawl',
                '',
                f"- Complete: `{liveness.get('complete')}`",
                f"- Pages fetched: {liveness.get('pages_fetched')} / {liveness.get('pages_expected')}",
                f"- Live listing IDs: {liveness.get('live_count')}",
                '',
            ])

        new_meta = search.get('new_mode') or {}
        if new_meta:
            lines.extend([
                '### New-listings crawl',
                '',
                f"- Pages fetched: {new_meta.get('pages_fetched')}",
                f"- Stopped because: {new_meta.get('stop_reason')}",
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
