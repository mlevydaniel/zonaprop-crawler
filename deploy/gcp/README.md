# Deploy the tracker on Google Compute Engine

The daily crawler is meant to run on a small dedicated VM. The VM uses its
attached service account for BigQuery and Cloud Storage; no JSON key is stored
on disk.

Default size is **e2-small** (2 vCPU, 2 GB). Playwright + headed Chromium does
not fit comfortably on e2-micro. The install script adds a 2 GB swap file.

## Environment

```bash
export PROJECT_ID="your-gcp-project"
export ZONE="southamerica-east1-a"
export VM_NAME="zonaprop-tracker"
export MACHINE_TYPE="e2-small"
export BQ_DATASET="zonaprop"
export GCS_BUCKET="${PROJECT_ID}-zonaprop-reports"
export REPO_URL="https://github.com/mlevydaniel/zonaprop-crawler.git"
export REPO_REF="main"
```

## IAM

Provisioner (minimum): `roles/compute.instanceAdmin.v1`,
`roles/iam.serviceAccountAdmin`, `roles/iam.serviceAccountUser`,
`roles/bigquery.admin`, `roles/storage.admin`,
`roles/serviceusage.serviceUsageAdmin`.

VM service account (minimum):
- `roles/bigquery.jobUser` on the project
- `roles/bigquery.dataEditor` on dataset `zonaprop`
- `roles/storage.objectAdmin` on the reports bucket
- `roles/logging.logWriter` (optional)

## Provision

```bash
bash deploy/gcp/provision.sh
```

The script is idempotent: it creates the service account, dataset, bucket and
VM if missing, then installs or updates the app.

## Schedule

- `zonaprop-tracker.timer`: daily at 09:00 America/Argentina/Buenos_Aires
- optional `zonaprop-new.timer`: extra new-listings passes, disabled by default

```bash
sudo systemctl enable --now zonaprop-new.timer
```

Logs: `journalctl -u zonaprop-tracker.service -f`

Reports: BigQuery `daily_reports` and `gs://BUCKET/reports/YYYY-MM-DD.md`.
The VM does not commit reports to git.

## Optional proxy

Add to `/etc/zonaprop-tracker.env`:

```bash
ZONAPROP_PROXY_MODE=fallback
ZONAPROP_PROXY_URL=http://USER:PASS@proxy-host:port
```
