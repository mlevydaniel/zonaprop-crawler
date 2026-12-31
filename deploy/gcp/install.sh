#!/usr/bin/env bash
# Install or update the tracker on the VM. Idempotent.

set -euo pipefail

APP_DIR="${APP_DIR:-/opt/zonaprop-crawler}"
REPO_URL="${REPO_URL:-https://github.com/mlevydaniel/zonaprop-crawler.git}"
REPO_REF="${REPO_REF:-main}"
APP_USER="${APP_USER:-zonaprop}"
GCP_PROJECT="${GCP_PROJECT:-}"
BQ_DATASET="${BQ_DATASET:-zonaprop}"
GCS_BUCKET="${GCS_BUCKET:-}"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "install.sh must run as root" >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
timedatectl set-timezone America/Argentina/Buenos_Aires || true

apt-get update
apt-get install -y git python3 python3-venv python3-pip xvfb ca-certificates fonts-liberation wget gnupg

if ! swapon --show | grep -q '/swapfile'; then
  fallocate -l 2G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=2048
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

if ! id -u "${APP_USER}" >/dev/null 2>&1; then
  useradd --system --create-home --shell /bin/bash "${APP_USER}"
fi

if [[ ! -d "${APP_DIR}/.git" ]]; then
  git clone "${REPO_URL}" "${APP_DIR}"
fi

git -C "${APP_DIR}" fetch --all --tags
git -C "${APP_DIR}" checkout "${REPO_REF}"
git -C "${APP_DIR}" pull --ff-only origin "${REPO_REF}" || true

python3 -m venv "${APP_DIR}/venv"
"${APP_DIR}/venv/bin/pip" install --upgrade pip
"${APP_DIR}/venv/bin/pip" install -r "${APP_DIR}/requirements.txt"
"${APP_DIR}/venv/bin/playwright" install --with-deps chromium

mkdir -p "${APP_DIR}/storage/local" "${APP_DIR}/storage/reports"
chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}"

install -m 0644 "${APP_DIR}/deploy/gcp/zonaprop-tracker.service" /etc/systemd/system/zonaprop-tracker.service
install -m 0644 "${APP_DIR}/deploy/gcp/zonaprop-tracker.timer" /etc/systemd/system/zonaprop-tracker.timer
install -m 0644 "${APP_DIR}/deploy/gcp/zonaprop-new.service" /etc/systemd/system/zonaprop-new.service
install -m 0644 "${APP_DIR}/deploy/gcp/zonaprop-new.timer" /etc/systemd/system/zonaprop-new.timer

cat > /etc/zonaprop-tracker.env <<EOF
GCP_PROJECT=${GCP_PROJECT}
GOOGLE_CLOUD_PROJECT=${GCP_PROJECT}
BQ_DATASET=${BQ_DATASET}
GCS_BUCKET=${GCS_BUCKET}
ZONAPROP_CONFIG=${APP_DIR}/config/searches.yaml
EOF
chmod 0644 /etc/zonaprop-tracker.env

systemctl daemon-reload
systemctl enable --now zonaprop-tracker.timer
systemctl disable zonaprop-new.timer >/dev/null 2>&1 || true
