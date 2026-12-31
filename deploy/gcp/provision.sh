#!/usr/bin/env bash
# Idempotent provisioning of the Zonaprop tracker VM.

set -euo pipefail

PROJECT_ID="${PROJECT_ID:?Set PROJECT_ID}"
ZONE="${ZONE:-southamerica-east1-a}"
VM_NAME="${VM_NAME:-zonaprop-tracker}"
MACHINE_TYPE="${MACHINE_TYPE:-e2-small}"
BQ_DATASET="${BQ_DATASET:-zonaprop}"
GCS_BUCKET="${GCS_BUCKET:-${PROJECT_ID}-zonaprop-reports}"
REPO_URL="${REPO_URL:-https://github.com/mlevydaniel/zonaprop-crawler.git}"
REPO_REF="${REPO_REF:-main}"
SA_NAME="${SA_NAME:-zonaprop-tracker}"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
REGION="${ZONE%-*}"

gcloud config set project "${PROJECT_ID}" >/dev/null

gcloud services enable \
  compute.googleapis.com \
  bigquery.googleapis.com \
  storage.googleapis.com \
  iam.googleapis.com \
  logging.googleapis.com \
  --project "${PROJECT_ID}"

if ! gcloud iam service-accounts describe "${SA_EMAIL}" --project "${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud iam service-accounts create "${SA_NAME}" \
    --project "${PROJECT_ID}" \
    --display-name "Zonaprop tracker VM"
fi

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member "serviceAccount:${SA_EMAIL}" \
  --role "roles/bigquery.jobUser" \
  --condition=None >/dev/null

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member "serviceAccount:${SA_EMAIL}" \
  --role "roles/logging.logWriter" \
  --condition=None >/dev/null

if ! bq --project_id="${PROJECT_ID}" show "${BQ_DATASET}" >/dev/null 2>&1; then
  bq --project_id="${PROJECT_ID}" --location=US mk --dataset "${BQ_DATASET}"
fi

bq --project_id="${PROJECT_ID}" add-iam-policy-binding \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/bigquery.dataEditor" \
  "${PROJECT_ID}:${BQ_DATASET}" >/dev/null || true

if ! gcloud storage buckets describe "gs://${GCS_BUCKET}" --project "${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://${GCS_BUCKET}" \
    --project "${PROJECT_ID}" \
    --location "${REGION}" \
    --uniform-bucket-level-access
fi

gcloud storage buckets add-iam-policy-binding "gs://${GCS_BUCKET}" \
  --member "serviceAccount:${SA_EMAIL}" \
  --role "roles/storage.objectAdmin" >/dev/null

STARTUP_SCRIPT="$(mktemp)"
cat > "${STARTUP_SCRIPT}" <<EOF
#!/bin/bash
set -euo pipefail
export REPO_URL="${REPO_URL}"
export REPO_REF="${REPO_REF}"
export GCP_PROJECT="${PROJECT_ID}"
export BQ_DATASET="${BQ_DATASET}"
export GCS_BUCKET="${GCS_BUCKET}"
if [[ ! -d /opt/zonaprop-crawler/.git ]]; then
  apt-get update
  apt-get install -y git
  git clone --branch "${REPO_REF}" "${REPO_URL}" /opt/zonaprop-crawler || git clone "${REPO_URL}" /opt/zonaprop-crawler
fi
bash /opt/zonaprop-crawler/deploy/gcp/install.sh
EOF

if ! gcloud compute instances describe "${VM_NAME}" --zone "${ZONE}" --project "${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud compute instances create "${VM_NAME}" \
    --project "${PROJECT_ID}" \
    --zone "${ZONE}" \
    --machine-type "${MACHINE_TYPE}" \
    --image-family ubuntu-2204-lts \
    --image-project ubuntu-os-cloud \
    --boot-disk-size 20GB \
    --service-account "${SA_EMAIL}" \
    --scopes cloud-platform \
    --metadata-from-file startup-script="${STARTUP_SCRIPT}" \
    --tags zonaprop-tracker
else
  gcloud compute instances add-metadata "${VM_NAME}" \
    --zone "${ZONE}" \
    --project "${PROJECT_ID}" \
    --metadata-from-file startup-script="${STARTUP_SCRIPT}"
  gcloud compute ssh "${VM_NAME}" --zone "${ZONE}" --project "${PROJECT_ID}" --command \
    "sudo REPO_URL='${REPO_URL}' REPO_REF='${REPO_REF}' GCP_PROJECT='${PROJECT_ID}' BQ_DATASET='${BQ_DATASET}' GCS_BUCKET='${GCS_BUCKET}' bash -lc 'if [[ -d /opt/zonaprop-crawler ]]; then bash /opt/zonaprop-crawler/deploy/gcp/install.sh; fi'"
fi

rm -f "${STARTUP_SCRIPT}"
echo "Provision complete. SSH: gcloud compute ssh ${VM_NAME} --zone ${ZONE} --project ${PROJECT_ID}"
