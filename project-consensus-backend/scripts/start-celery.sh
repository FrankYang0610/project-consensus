#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

# Celery resolves the configured broker itself, including managed Redis.
if [[ -x .venv/bin/celery ]]; then
  source .venv/bin/activate
fi
exec celery -A config worker \
  --loglevel=info \
  --concurrency="${CELERY_WORKER_CONCURRENCY:-8}" \
  --max-tasks-per-child=1000 \
  --time-limit=300 \
  --soft-time-limit=240
