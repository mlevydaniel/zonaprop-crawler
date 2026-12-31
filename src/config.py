import os
from copy import deepcopy
from typing import Any, Dict, List, Optional

import yaml


DEFAULT_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'config',
    'searches.yaml',
)


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    """Load YAML config and apply environment overrides."""
    config_path = path or os.environ.get('ZONAPROP_CONFIG', DEFAULT_CONFIG_PATH)
    with open(config_path, 'r', encoding='utf-8') as handle:
        config = yaml.safe_load(handle) or {}

    config.setdefault('bigquery', {})
    config.setdefault('gcs', {})
    config.setdefault('crawler', {})
    config.setdefault('searches', [])

    project = (
        os.environ.get('GCP_PROJECT')
        or os.environ.get('GOOGLE_CLOUD_PROJECT')
        or config['bigquery'].get('project_id')
        or ''
    )
    dataset = os.environ.get('BQ_DATASET') or config['bigquery'].get('dataset') or 'zonaprop'
    bucket = os.environ.get('GCS_BUCKET') or config['gcs'].get('bucket') or ''

    config['bigquery']['project_id'] = project
    config['bigquery']['dataset'] = dataset
    config['gcs']['bucket'] = bucket
    config['gcs'].setdefault('reports_prefix', 'reports')
    config['_config_path'] = config_path
    return config


def enabled_searches(config: Dict[str, Any], search_name: str = 'all') -> List[Dict[str, Any]]:
    """Return enabled searches, optionally filtered by name."""
    searches = []
    for raw in config.get('searches') or []:
        search = deepcopy(raw)
        if not search.get('enabled', True):
            continue
        if search_name not in ('all', None, '') and search.get('name') != search_name:
            continue
        searches.append(search)

    if search_name not in ('all', None, '') and not searches:
        raise ValueError(f"Search '{search_name}' was not found or is disabled")
    return searches
