"""Command-line entry point: python -m zonaprop run --search all --mode all"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import List

# Allow `python -m zonaprop` from the repository root.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.config import enabled_searches, load_config
from src.reports import build_report_payload, render_markdown, today_ba, write_local_report
from src.repositories import ZonapropRepository
from src.services import ScraperService
from src.storage import GcsReportWriter, build_storage
from src.tracker import CrawlError, Tracker


EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_CONFIG = 2
EXIT_BLOCKED = 3
EXIT_PARTIAL = 4
EXIT_STORAGE = 5


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format='%(asctime)s - %(levelname)s - %(name)s - %(message)s',
        stream=sys.stdout,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='zonaprop',
        description='Daily Zonaprop tracker: new listings and liveness checks.',
    )
    sub = parser.add_subparsers(dest='command', required=True)

    run = sub.add_parser('run', help='Run the tracker')
    run.add_argument('--search', default='all', help="Search name or 'all'")
    run.add_argument('--mode', choices=['new', 'liveness', 'all'], default='all')
    run.add_argument('--config', default=None, help='Path to searches.yaml')
    run.add_argument('--dry-run', action='store_true', help='Skip BigQuery/GCS and write local files')
    run.add_argument('--max-pages', type=int, default=None, help='Optional page cap (testing)')
    run.add_argument('--local-dir', default='storage/local', help='Dry-run storage directory')
    run.add_argument('--report-dir', default='storage/reports', help='Local report output directory')
    run.add_argument('--verbose', action='store_true')

    init_bq = sub.add_parser('init-bq', help='Create BigQuery dataset, tables and view if missing')
    init_bq.add_argument('--config', default=None)
    init_bq.add_argument('--verbose', action='store_true')

    return parser


def cmd_init_bq(args) -> int:
    config = load_config(args.config)
    try:
        storage = build_storage(config, dry_run=False, local_dir='storage/local')
        storage.close()
    except Exception as exc:
        logging.getLogger(__name__).error('BigQuery init failed: %s', exc)
        return EXIT_STORAGE
    logging.getLogger(__name__).info('BigQuery dataset, tables and view are ready')
    return EXIT_OK


def cmd_run(args) -> int:
    logger = logging.getLogger(__name__)
    try:
        config = load_config(args.config)
        searches = enabled_searches(config, args.search)
    except Exception as exc:
        logger.error('Configuration error: %s', exc)
        return EXIT_CONFIG

    if not searches:
        logger.error('No enabled searches found')
        return EXIT_CONFIG

    crawler_cfg = config.get('crawler') or {}
    today = today_ba()
    dry_run = bool(args.dry_run)

    try:
        storage = build_storage(config, dry_run=dry_run, local_dir=args.local_dir)
    except Exception as exc:
        logger.error('Storage init failed: %s', exc)
        return EXIT_STORAGE

    proxy_cfg = config.get('proxy') or {}
    try:
        service = ScraperService(
            min_delay_seconds=float(crawler_cfg.get('min_delay_seconds', 3)),
            max_delay_seconds=float(crawler_cfg.get('max_delay_seconds', 7)),
            request_timeout_ms=int(crawler_cfg.get('request_timeout_ms', 45000)),
            max_retries=int(crawler_cfg.get('max_retries', 3)),
            proxy_mode=proxy_cfg.get('mode') or 'off',
            proxy_url=proxy_cfg.get('url') or None,
        )
    except Exception as exc:
        logger.error('Configuration error: %s', exc)
        return EXIT_CONFIG
    repository = ZonapropRepository(
        service,
        skip_developments=bool(crawler_cfg.get('skip_developments', True)),
    )
    tracker = Tracker(repository, storage, crawler_cfg)

    search_results: List[dict] = []
    exit_code = EXIT_OK
    success = True

    try:
        service.start()
        for search in searches:
            logger.info("Running search %s mode=%s", search['name'], args.mode)
            try:
                result = tracker.run_search(
                    search,
                    mode=args.mode,
                    max_pages=args.max_pages,
                    today=today,
                )
                search_results.append(result)
                liveness = result.get('liveness') or {}
                if args.mode in ('liveness', 'all') and liveness and not liveness.get('complete'):
                    success = False
                    exit_code = EXIT_PARTIAL
                    logger.error(
                        'Liveness crawl for %s was incomplete; delisting was skipped',
                        search['name'],
                    )
            except CrawlError as exc:
                success = False
                exit_code = EXIT_PARTIAL if 'incomplete' in str(exc).lower() or 'max_pages' in str(exc) else EXIT_BLOCKED
                logger.error('Crawl error for %s: %s', search['name'], exc)
                search_results.append({
                    'name': search['name'],
                    'new_listings': [],
                    'delisted': [],
                    'price_changes': [],
                    'error': str(exc),
                })
            except Exception as exc:
                success = False
                exit_code = EXIT_FAILURE
                logger.exception('Unexpected error for %s: %s', search['name'], exc)
                search_results.append({
                    'name': search['name'],
                    'new_listings': [],
                    'delisted': [],
                    'price_changes': [],
                    'error': str(exc),
                })
    finally:
        service.close()

    fetch_stats = service.stats_snapshot()
    logger.info(
        "Fetch stats: challenges=%s proxy_requests=%s requests_ok=%s/%s proxy_mode=%s",
        fetch_stats.get('cloudflare_challenges'),
        fetch_stats.get('proxy_requests'),
        fetch_stats.get('requests_ok'),
        fetch_stats.get('requests_attempted'),
        fetch_stats.get('proxy_mode'),
    )

    payload = build_report_payload(
        report_date=today,
        search_results=search_results,
        run_meta={
            'mode': args.mode,
            'search': args.search,
            'dry_run': dry_run,
            'success': success,
            'max_pages': args.max_pages,
            'fetch': fetch_stats,
        },
    )
    markdown = render_markdown(payload)
    json_payload = json.dumps(payload, ensure_ascii=False, indent=2, default=str)

    try:
        local_paths = write_local_report(args.report_dir, today, markdown, payload)
        logger.info('Wrote local report to %s', local_paths['markdown'])

        gcs_uri = None
        if not dry_run:
            bucket = (config.get('gcs') or {}).get('bucket')
            prefix = (config.get('gcs') or {}).get('reports_prefix') or 'reports'
            if bucket:
                writer = GcsReportWriter(bucket, prefix)
                uris = writer.upload_report(today.isoformat(), markdown, json_payload)
                gcs_uri = uris['markdown']
                logger.info('Uploaded report to %s', gcs_uri)
            else:
                logger.warning('GCS_BUCKET is not set; report was not uploaded to Cloud Storage')

            storage.write_daily_report({
                'report_date': today.isoformat(),
                'search_name': 'all' if args.search == 'all' else args.search,
                'markdown': markdown,
                'json_payload': json_payload,
                'gcs_uri': gcs_uri,
                'created_at': payload['generated_at'],
            })
        else:
            storage.write_daily_report({
                'report_date': today.isoformat(),
                'search_name': 'all' if args.search == 'all' else args.search,
                'markdown': markdown,
                'json_payload': json_payload,
                'gcs_uri': None,
                'created_at': payload['generated_at'],
            })
    except Exception as exc:
        logger.error('Failed to persist daily report: %s', exc)
        return EXIT_STORAGE

    print(markdown)
    return exit_code if not success else EXIT_OK


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    setup_logging(getattr(args, 'verbose', False))
    if args.command == 'run':
        return cmd_run(args)
    if args.command == 'init-bq':
        return cmd_init_bq(args)
    parser.error('Unknown command')
    return EXIT_FAILURE


if __name__ == '__main__':
    raise SystemExit(main())
