#!/usr/bin/env bash
# Local only. Rebuild this Compose project's database and Redis volumes.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

# A reviewed incremental teacher package is never a legacy seed.
python3 -B teachers/seed_guard.py
source scripts/dev-common.sh
prepare_local_backend

python -B -m scripts.check_local_reset
docker compose down --volumes
start_local_services
python manage.py migrate --noinput
run_local_backend
