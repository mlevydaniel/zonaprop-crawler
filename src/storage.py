"""Persistence for listings, daily observations, crawl runs and reports.

Two backends share the same interface:
- BigQuery (+ optional GCS) for the production VM, using Application Default
  Credentials from the attached service account.
- Local JSON files for --dry-run, so the crawler can be tested without GCP.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, timezone
from typing import Dict, Iterable, List, Optional, Set

from src.models import Listing
from src.utils import parse_float, parse_int, price_per_m2

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def listing_to_row(listing: Listing, search_name: str, today: date) -> Dict:
    price = parse_int(listing.price)
    m2_total = parse_float(listing.total_area)
    scraped_at = utc_now_iso()
    return {
        'listing_id': str(listing.id),
        'search_name': search_name,
        'url': listing.url,
        'title': listing.title,
        'barrio': listing.location_area,
        'address': listing.location_address,
        'price': price,
        'currency': listing.currency,
        'expenses': parse_int(listing.expenses),
        'm2_total': m2_total,
        'm2_covered': parse_float(listing.covered_area),
        'rooms': parse_int(listing.rooms),
        'bedrooms': parse_int(listing.bedrooms),
        'bathrooms': parse_int(listing.bathrooms),
        'parking_spaces': parse_int(listing.parking_spaces),
        'age': parse_int(listing.age),
        'publisher_name': listing.publisher_name,
        'publisher_id': listing.publisher_id,
        'publisher_url': listing.publisher_url,
        'publication_date': listing.publication_date,
        'publication_label': listing.publication_label,
        'photo_url': listing.photo_url,
        'property_type': listing.property_type,
        'description': listing.description,
        'features': json.dumps(listing.features or [], ensure_ascii=False),
        'price_per_m2': price_per_m2(price, m2_total),
        'scraped_at': scraped_at,
        'first_seen': scraped_at,
        'last_seen': scraped_at,
        'is_live': True,
        'updated_at': scraped_at,
    }


class StorageBackend:
    def known_listing_ids(self, search_name: str) -> Set[str]:
        raise NotImplementedError

    def get_listing(self, search_name: str, listing_id: str) -> Optional[Dict]:
        raise NotImplementedError

    def list_listings(self, search_name: str) -> List[Dict]:
        raise NotImplementedError

    def upsert_listings(self, rows: List[Dict]) -> None:
        raise NotImplementedError

    def write_observations(self, rows: List[Dict]) -> None:
        raise NotImplementedError

    def write_crawl_run(self, row: Dict) -> None:
        raise NotImplementedError

    def write_daily_report(self, row: Dict) -> None:
        raise NotImplementedError

    def mark_seen(self, search_name: str, listing_ids: Iterable[str], today: date) -> None:
        raise NotImplementedError

    def apply_liveness(
        self,
        search_name: str,
        live_ids: Set[str],
        today: date,
        delist_after_missing_runs: int,
        crawl_complete: bool,
    ) -> List[Dict]:
        raise NotImplementedError

    def close(self) -> None:
        return None


class LocalStorage(StorageBackend):
    """JSON-file storage used by --dry-run."""

    def __init__(self, root: str = 'storage/local'):
        self.root = root
        os.makedirs(self.root, exist_ok=True)
        self.listings_path = os.path.join(self.root, 'listings.json')
        self.observations_path = os.path.join(self.root, 'observations.json')
        self.runs_path = os.path.join(self.root, 'crawl_runs.json')
        self.reports_path = os.path.join(self.root, 'daily_reports.json')
        self.listings = self._read(self.listings_path)
        self.observations = self._read(self.observations_path)
        self.runs = self._read(self.runs_path)
        self.reports = self._read(self.reports_path)

    def _read(self, path: str) -> List[Dict]:
        if not os.path.exists(path):
            return []
        with open(path, 'r', encoding='utf-8') as handle:
            return json.load(handle)

    def _write(self, path: str, rows: List[Dict]) -> None:
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(rows, handle, ensure_ascii=False, indent=2)

    def _key(self, search_name: str, listing_id: str) -> str:
        return f'{search_name}::{listing_id}'

    def known_listing_ids(self, search_name: str) -> Set[str]:
        return {
            row['listing_id']
            for row in self.listings
            if row.get('search_name') == search_name
        }

    def get_listing(self, search_name: str, listing_id: str) -> Optional[Dict]:
        for row in self.listings:
            if row.get('search_name') == search_name and row.get('listing_id') == str(listing_id):
                return row
        return None

    def list_listings(self, search_name: str) -> List[Dict]:
        return [row for row in self.listings if row.get('search_name') == search_name]

    def upsert_listings(self, rows: List[Dict]) -> None:
        index = {
            self._key(row['search_name'], row['listing_id']): i
            for i, row in enumerate(self.listings)
        }
        for row in rows:
            key = self._key(row['search_name'], row['listing_id'])
            if key in index:
                existing = self.listings[index[key]]
                first_seen = existing.get('first_seen') or row.get('first_seen')
                existing.update(row)
                existing['first_seen'] = first_seen
                existing['is_live'] = True
                existing['delisted_date'] = None
                existing['first_missing_date'] = None
                existing['missing_run_count'] = 0
            else:
                row = dict(row)
                row.setdefault('missing_run_count', 0)
                row.setdefault('delisted_date', None)
                row.setdefault('first_missing_date', None)
                self.listings.append(row)
        self._write(self.listings_path, self.listings)

    def write_observations(self, rows: List[Dict]) -> None:
        keys = {
            (row['observation_date'], row['search_name'], row['listing_id'], row.get('crawl_mode'))
            for row in self.observations
        }
        for row in rows:
            key = (row['observation_date'], row['search_name'], row['listing_id'], row.get('crawl_mode'))
            if key in keys:
                self.observations = [
                    existing for existing in self.observations
                    if (existing['observation_date'], existing['search_name'], existing['listing_id'], existing.get('crawl_mode')) != key
                ]
            self.observations.append(row)
        self._write(self.observations_path, self.observations)

    def write_crawl_run(self, row: Dict) -> None:
        self.runs.append(row)
        self._write(self.runs_path, self.runs)

    def write_daily_report(self, row: Dict) -> None:
        self.reports = [
            existing for existing in self.reports
            if not (
                existing.get('report_date') == row.get('report_date')
                and existing.get('search_name') == row.get('search_name')
            )
        ]
        self.reports.append(row)
        self._write(self.reports_path, self.reports)

    def mark_seen(self, search_name: str, listing_ids: Iterable[str], today: date) -> None:
        ids = {str(listing_id) for listing_id in listing_ids}
        for row in self.listings:
            if row.get('search_name') == search_name and row.get('listing_id') in ids:
                now = utc_now_iso()
                row['last_seen'] = now
                row['scraped_at'] = now
                row['is_live'] = True
                row['missing_run_count'] = 0
                row['first_missing_date'] = None
                row['delisted_date'] = None
                row['updated_at'] = now
        self._write(self.listings_path, self.listings)

    def apply_liveness(
        self,
        search_name: str,
        live_ids: Set[str],
        today: date,
        delist_after_missing_runs: int,
        crawl_complete: bool,
    ) -> List[Dict]:
        delisted_today = []
        if not crawl_complete:
            logger.warning(
                "Skipping delist updates for %s because the liveness crawl was incomplete",
                search_name,
            )
            self.mark_seen(search_name, live_ids, today)
            return delisted_today

        for row in self.listings:
            if row.get('search_name') != search_name:
                continue
            listing_id = row['listing_id']
            now = utc_now_iso()
            if listing_id in live_ids:
                row['last_seen'] = now
                row['scraped_at'] = now
                row['is_live'] = True
                row['missing_run_count'] = 0
                row['first_missing_date'] = None
                row['delisted_date'] = None
                row['updated_at'] = now
                continue

            missing = int(row.get('missing_run_count') or 0) + 1
            row['missing_run_count'] = missing
            if not row.get('first_missing_date'):
                row['first_missing_date'] = now
            if missing >= delist_after_missing_runs and not row.get('delisted_date'):
                row['delisted_date'] = row['first_missing_date']
                row['is_live'] = False
                delisted_today.append(dict(row))
            row['updated_at'] = now

        self._write(self.listings_path, self.listings)
        return delisted_today


class BigQueryStorage(StorageBackend):
    """BigQuery storage. Creates dataset/tables/view if they do not exist."""

    LISTINGS_SCHEMA = [
        ('listing_id', 'STRING'),
        ('search_name', 'STRING'),
        ('url', 'STRING'),
        ('title', 'STRING'),
        ('barrio', 'STRING'),
        ('address', 'STRING'),
        ('price', 'INT64'),
        ('currency', 'STRING'),
        ('expenses', 'INT64'),
        ('m2_total', 'FLOAT64'),
        ('m2_covered', 'FLOAT64'),
        ('rooms', 'INT64'),
        ('bedrooms', 'INT64'),
        ('bathrooms', 'INT64'),
        ('parking_spaces', 'INT64'),
        ('age', 'INT64'),
        ('publisher_name', 'STRING'),
        ('publisher_id', 'STRING'),
        ('publisher_url', 'STRING'),
        ('publication_date', 'STRING'),
        ('publication_label', 'STRING'),
        ('photo_url', 'STRING'),
        ('property_type', 'STRING'),
        ('description', 'STRING'),
        ('features', 'STRING'),
        ('price_per_m2', 'FLOAT64'),
        ('scraped_at', 'TIMESTAMP'),
        ('first_seen', 'TIMESTAMP'),
        ('last_seen', 'TIMESTAMP'),
        ('delisted_date', 'TIMESTAMP'),
        ('first_missing_date', 'TIMESTAMP'),
        ('missing_run_count', 'INT64'),
        ('is_live', 'BOOL'),
        ('updated_at', 'TIMESTAMP'),
    ]

    OBSERVATIONS_SCHEMA = [
        ('observation_date', 'DATE'),
        ('listing_id', 'STRING'),
        ('search_name', 'STRING'),
        ('live', 'BOOL'),
        ('price', 'INT64'),
        ('currency', 'STRING'),
        ('crawl_mode', 'STRING'),
        ('observed_at', 'TIMESTAMP'),
    ]

    RUNS_SCHEMA = [
        ('run_id', 'STRING'),
        ('run_date', 'DATE'),
        ('search_name', 'STRING'),
        ('mode', 'STRING'),
        ('started_at', 'TIMESTAMP'),
        ('finished_at', 'TIMESTAMP'),
        ('success', 'BOOL'),
        ('pages_expected', 'INT64'),
        ('pages_fetched', 'INT64'),
        ('listings_seen', 'INT64'),
        ('error', 'STRING'),
    ]

    REPORTS_SCHEMA = [
        ('report_date', 'DATE'),
        ('search_name', 'STRING'),
        ('markdown', 'STRING'),
        ('json_payload', 'STRING'),
        ('gcs_uri', 'STRING'),
        ('created_at', 'TIMESTAMP'),
    ]

    def __init__(self, project_id: str, dataset: str, location: str = 'US'):
        from google.cloud import bigquery

        if not project_id:
            raise ValueError('GCP project id is required for BigQuery storage')
        self.project_id = project_id
        self.dataset = dataset
        self.location = location
        self.client = bigquery.Client(project=project_id)
        self.bigquery = bigquery
        self.ensure_tables()

    def table_id(self, name: str) -> str:
        return f'{self.project_id}.{self.dataset}.{name}'

    def ensure_tables(self) -> None:
        from google.cloud.exceptions import NotFound

        dataset_ref = self.bigquery.Dataset(f'{self.project_id}.{self.dataset}')
        dataset_ref.location = self.location
        try:
            self.client.get_dataset(dataset_ref)
        except NotFound:
            logger.info('Creating BigQuery dataset %s', self.dataset)
            self.client.create_dataset(dataset_ref, exists_ok=True)

        self._ensure_table('listings', self.LISTINGS_SCHEMA)
        self._ensure_table('listing_observations', self.OBSERVATIONS_SCHEMA)
        self._ensure_table('crawl_runs', self.RUNS_SCHEMA)
        self._ensure_table('daily_reports', self.REPORTS_SCHEMA)
        self._ensure_status_view()

    def _ensure_table(self, name: str, schema_fields) -> None:
        from google.cloud.exceptions import NotFound

        table_id = self.table_id(name)
        try:
            table = self.client.get_table(table_id)
            self._ensure_columns(table, schema_fields)
        except NotFound:
            logger.info('Creating BigQuery table %s', table_id)
            schema = [self.bigquery.SchemaField(field, field_type) for field, field_type in schema_fields]
            table = self.bigquery.Table(table_id, schema=schema)
            self.client.create_table(table)

    def _ensure_columns(self, table, schema_fields) -> None:
        """Add missing columns and widen DATE seen/delist fields to TIMESTAMP."""
        existing = {field.name: field.field_type for field in table.schema}
        table_id = table.full_table_id.replace(':', '.')
        for name, field_type in schema_fields:
            current = existing.get(name)
            if current is None:
                logger.info('Adding column %s.%s %s', table_id, name, field_type)
                self.client.query(
                    f'ALTER TABLE `{table_id}` ADD COLUMN IF NOT EXISTS {name} {field_type}'
                ).result()
                continue
            if current == 'DATE' and field_type == 'TIMESTAMP':
                self._migrate_date_column_to_timestamp(table_id, name)

    def _migrate_date_column_to_timestamp(self, table_id: str, column: str) -> None:
        tmp = f'{column}_ts'
        logger.info('Migrating %s.%s from DATE to TIMESTAMP', table_id, column)
        self.client.query(
            f'ALTER TABLE `{table_id}` ADD COLUMN IF NOT EXISTS {tmp} TIMESTAMP'
        ).result()
        self.client.query(
            f'UPDATE `{table_id}` SET {tmp} = TIMESTAMP({column}) WHERE {tmp} IS NULL AND {column} IS NOT NULL'
        ).result()
        self.client.query(f'ALTER TABLE `{table_id}` DROP COLUMN {column}').result()
        self.client.query(
            f'ALTER TABLE `{table_id}` RENAME COLUMN {tmp} TO {column}'
        ).result()

    def _ensure_status_view(self) -> None:
        view_id = self.table_id('listing_status')
        sql = f"""
        CREATE OR REPLACE VIEW `{view_id}` AS
        SELECT
          listing_id,
          search_name,
          url,
          title,
          barrio,
          address,
          price,
          currency,
          m2_total,
          price_per_m2,
          rooms,
          first_seen,
          last_seen,
          delisted_date,
          first_missing_date,
          is_live,
          DATE_DIFF(
            DATE(COALESCE(delisted_date, CURRENT_TIMESTAMP())),
            DATE(first_seen),
            DAY
          ) AS days_on_market,
          scraped_at
        FROM `{self.table_id('listings')}`
        """
        self.client.query(sql).result()

    def _query(self, sql: str, params=None):
        job_config = self.bigquery.QueryJobConfig(query_parameters=params or [])
        return list(self.client.query(sql, job_config=job_config).result())

    def known_listing_ids(self, search_name: str) -> Set[str]:
        sql = f"""
        SELECT listing_id
        FROM `{self.table_id('listings')}`
        WHERE search_name = @search_name
        """
        params = [self.bigquery.ScalarQueryParameter('search_name', 'STRING', search_name)]
        return {row['listing_id'] for row in self._query(sql, params)}

    def get_listing(self, search_name: str, listing_id: str) -> Optional[Dict]:
        sql = f"""
        SELECT *
        FROM `{self.table_id('listings')}`
        WHERE search_name = @search_name AND listing_id = @listing_id
        LIMIT 1
        """
        params = [
            self.bigquery.ScalarQueryParameter('search_name', 'STRING', search_name),
            self.bigquery.ScalarQueryParameter('listing_id', 'STRING', str(listing_id)),
        ]
        rows = self._query(sql, params)
        return dict(rows[0]) if rows else None

    def list_listings(self, search_name: str) -> List[Dict]:
        sql = f"""
        SELECT *
        FROM `{self.table_id('listings')}`
        WHERE search_name = @search_name
        """
        params = [self.bigquery.ScalarQueryParameter('search_name', 'STRING', search_name)]
        return [dict(row) for row in self._query(sql, params)]

    def _load_temp_and_merge(self, table_name: str, rows: List[Dict], merge_sql: str) -> None:
        if not rows:
            return
        temp_name = f'_tmp_{table_name}_{utc_now().strftime("%Y%m%d%H%M%S%f")}'
        temp_id = self.table_id(temp_name)
        schema_map = {
            'listings': self.LISTINGS_SCHEMA,
            'listing_observations': self.OBSERVATIONS_SCHEMA,
            'crawl_runs': self.RUNS_SCHEMA,
            'daily_reports': self.REPORTS_SCHEMA,
        }
        schema = [
            self.bigquery.SchemaField(field, field_type)
            for field, field_type in schema_map[table_name]
        ]
        job_config = self.bigquery.LoadJobConfig(
            schema=schema,
            write_disposition='WRITE_TRUNCATE',
        )
        self.client.load_table_from_json(rows, temp_id, job_config=job_config).result()
        try:
            self.client.query(merge_sql.format(target=self.table_id(table_name), source=temp_id)).result()
        finally:
            self.client.delete_table(temp_id, not_found_ok=True)

    def upsert_listings(self, rows: List[Dict]) -> None:
        if not rows:
            return
        merge_sql = """
        MERGE `{target}` T
        USING `{source}` S
        ON T.listing_id = S.listing_id AND T.search_name = S.search_name
        WHEN MATCHED THEN UPDATE SET
          url = COALESCE(S.url, T.url),
          title = COALESCE(S.title, T.title),
          barrio = COALESCE(S.barrio, T.barrio),
          address = COALESCE(S.address, T.address),
          price = COALESCE(S.price, T.price),
          currency = COALESCE(S.currency, T.currency),
          expenses = COALESCE(S.expenses, T.expenses),
          m2_total = COALESCE(S.m2_total, T.m2_total),
          m2_covered = COALESCE(S.m2_covered, T.m2_covered),
          rooms = COALESCE(S.rooms, T.rooms),
          bedrooms = COALESCE(S.bedrooms, T.bedrooms),
          bathrooms = COALESCE(S.bathrooms, T.bathrooms),
          parking_spaces = COALESCE(S.parking_spaces, T.parking_spaces),
          age = COALESCE(S.age, T.age),
          publisher_name = COALESCE(S.publisher_name, T.publisher_name),
          publisher_id = COALESCE(S.publisher_id, T.publisher_id),
          publisher_url = COALESCE(S.publisher_url, T.publisher_url),
          publication_date = COALESCE(S.publication_date, T.publication_date),
          publication_label = COALESCE(S.publication_label, T.publication_label),
          photo_url = COALESCE(S.photo_url, T.photo_url),
          property_type = COALESCE(S.property_type, T.property_type),
          description = COALESCE(S.description, T.description),
          features = COALESCE(S.features, T.features),
          price_per_m2 = COALESCE(S.price_per_m2, T.price_per_m2),
          last_seen = S.last_seen,
          scraped_at = S.scraped_at,
          is_live = TRUE,
          delisted_date = NULL,
          first_missing_date = NULL,
          missing_run_count = 0,
          updated_at = S.updated_at
        WHEN NOT MATCHED THEN INSERT (
          listing_id, search_name, url, title, barrio, address, price, currency, expenses,
          m2_total, m2_covered, rooms, bedrooms, bathrooms, parking_spaces, age,
          publisher_name, publisher_id, publisher_url, publication_date, publication_label,
          photo_url, property_type, description, features, price_per_m2, scraped_at, first_seen, last_seen,
          delisted_date, first_missing_date, missing_run_count, is_live, updated_at
        ) VALUES (
          S.listing_id, S.search_name, S.url, S.title, S.barrio, S.address, S.price, S.currency, S.expenses,
          S.m2_total, S.m2_covered, S.rooms, S.bedrooms, S.bathrooms, S.parking_spaces, S.age,
          S.publisher_name, S.publisher_id, S.publisher_url, S.publication_date, S.publication_label,
          S.photo_url, S.property_type, S.description, S.features, S.price_per_m2, S.scraped_at, S.first_seen, S.last_seen,
          NULL, NULL, 0, TRUE, S.updated_at
        )
        """
        prepared = []
        for row in rows:
            item = dict(row)
            item.setdefault('delisted_date', None)
            item.setdefault('first_missing_date', None)
            item.setdefault('missing_run_count', 0)
            item.setdefault('is_live', True)
            prepared.append(item)
        self._load_temp_and_merge('listings', prepared, merge_sql)

    def write_observations(self, rows: List[Dict]) -> None:
        merge_sql = """
        MERGE `{target}` T
        USING `{source}` S
        ON T.observation_date = S.observation_date
           AND T.listing_id = S.listing_id
           AND T.search_name = S.search_name
           AND T.crawl_mode = S.crawl_mode
        WHEN MATCHED THEN UPDATE SET
          live = S.live,
          price = S.price,
          currency = S.currency,
          observed_at = S.observed_at
        WHEN NOT MATCHED THEN INSERT ROW
        """
        self._load_temp_and_merge('listing_observations', rows, merge_sql)

    def write_crawl_run(self, row: Dict) -> None:
        errors = self.client.insert_rows_json(self.table_id('crawl_runs'), [row])
        if errors:
            raise RuntimeError(f'Failed to insert crawl run: {errors}')

    def write_daily_report(self, row: Dict) -> None:
        merge_sql = """
        MERGE `{target}` T
        USING `{source}` S
        ON T.report_date = S.report_date AND T.search_name = S.search_name
        WHEN MATCHED THEN UPDATE SET
          markdown = S.markdown,
          json_payload = S.json_payload,
          gcs_uri = S.gcs_uri,
          created_at = S.created_at
        WHEN NOT MATCHED THEN INSERT ROW
        """
        self._load_temp_and_merge('daily_reports', [row], merge_sql)

    def mark_seen(self, search_name: str, listing_ids: Iterable[str], today: date) -> None:
        ids = [str(listing_id) for listing_id in listing_ids]
        if not ids:
            return
        sql = f"""
        UPDATE `{self.table_id('listings')}`
        SET last_seen = CURRENT_TIMESTAMP(),
            scraped_at = CURRENT_TIMESTAMP(),
            is_live = TRUE,
            missing_run_count = 0,
            first_missing_date = NULL,
            delisted_date = NULL,
            updated_at = CURRENT_TIMESTAMP()
        WHERE search_name = @search_name
          AND listing_id IN UNNEST(@listing_ids)
        """
        params = [
            self.bigquery.ScalarQueryParameter('search_name', 'STRING', search_name),
            self.bigquery.ArrayQueryParameter('listing_ids', 'STRING', ids),
        ]
        self.client.query(sql, job_config=self.bigquery.QueryJobConfig(query_parameters=params)).result()

    def apply_liveness(
        self,
        search_name: str,
        live_ids: Set[str],
        today: date,
        delist_after_missing_runs: int,
        crawl_complete: bool,
    ) -> List[Dict]:
        self.mark_seen(search_name, live_ids, today)
        if not crawl_complete:
            logger.warning(
                "Skipping delist updates for %s because the liveness crawl was incomplete",
                search_name,
            )
            return []

        sql = f"""
        UPDATE `{self.table_id('listings')}`
        SET missing_run_count = IFNULL(missing_run_count, 0) + 1,
            first_missing_date = IFNULL(first_missing_date, CURRENT_TIMESTAMP()),
            updated_at = CURRENT_TIMESTAMP()
        WHERE search_name = @search_name
          AND listing_id NOT IN UNNEST(@listing_ids)
          AND IFNULL(is_live, TRUE) = TRUE
        """
        params = [
            self.bigquery.ScalarQueryParameter('search_name', 'STRING', search_name),
            self.bigquery.ArrayQueryParameter('listing_ids', 'STRING', list(live_ids) or ['']),
        ]
        self.client.query(sql, job_config=self.bigquery.QueryJobConfig(query_parameters=params)).result()

        delist_sql = f"""
        UPDATE `{self.table_id('listings')}`
        SET is_live = FALSE,
            delisted_date = first_missing_date,
            updated_at = CURRENT_TIMESTAMP()
        WHERE search_name = @search_name
          AND IFNULL(is_live, TRUE) = TRUE
          AND IFNULL(missing_run_count, 0) >= @threshold
          AND listing_id NOT IN UNNEST(@listing_ids)
        """
        delist_params = [
            self.bigquery.ScalarQueryParameter('search_name', 'STRING', search_name),
            self.bigquery.ScalarQueryParameter('threshold', 'INT64', delist_after_missing_runs),
            self.bigquery.ArrayQueryParameter('listing_ids', 'STRING', list(live_ids) or ['']),
        ]
        self.client.query(
            delist_sql,
            job_config=self.bigquery.QueryJobConfig(query_parameters=delist_params),
        ).result()

        select_sql = f"""
        SELECT *
        FROM `{self.table_id('listings')}`
        WHERE search_name = @search_name
          AND DATE(delisted_date) = @today
        """
        select_params = [
            self.bigquery.ScalarQueryParameter('search_name', 'STRING', search_name),
            self.bigquery.ScalarQueryParameter('today', 'DATE', today.isoformat()),
        ]
        return [dict(row) for row in self._query(select_sql, select_params)]


class GcsReportWriter:
    def __init__(self, bucket_name: str, prefix: str = 'reports'):
        from google.cloud import storage

        if not bucket_name:
            raise ValueError('GCS bucket name is required')
        self.bucket_name = bucket_name
        self.prefix = prefix.strip('/')
        self.client = storage.Client()
        self.bucket = self.client.bucket(bucket_name)

    def upload_report(self, report_date: str, markdown: str, json_payload: str) -> Dict[str, str]:
        md_blob = self.bucket.blob(f'{self.prefix}/{report_date}.md')
        json_blob = self.bucket.blob(f'{self.prefix}/{report_date}.json')
        md_blob.upload_from_string(markdown, content_type='text/markdown; charset=utf-8')
        json_blob.upload_from_string(json_payload, content_type='application/json; charset=utf-8')
        return {
            'markdown': f'gs://{self.bucket_name}/{self.prefix}/{report_date}.md',
            'json': f'gs://{self.bucket_name}/{self.prefix}/{report_date}.json',
        }


def build_storage(config: dict, dry_run: bool, local_dir: str) -> StorageBackend:
    if dry_run:
        logger.info('Using local dry-run storage at %s', local_dir)
        return LocalStorage(local_dir)
    bq = config.get('bigquery') or {}
    return BigQueryStorage(
        project_id=bq.get('project_id'),
        dataset=bq.get('dataset') or 'zonaprop',
        location=bq.get('location') or 'US',
    )
