#!/usr/bin/env bash
# Start the existing local services without migrating or clearing data.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
source scripts/dev-common.sh
prepare_local_backend
start_local_services
run_local_backend
