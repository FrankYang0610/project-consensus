#!/usr/bin/env bash
# Shared by dev-reset.sh and dev-restart.sh after changing to the backend root.

prepare_local_backend() {
  if [[ ! -d .venv ]]; then
    "${PYTHON:-python3.13}" -m venv .venv
  fi
  source .venv/bin/activate

  if [[ ! -f requirements.txt || ${FORCE_COMPILE:-0} == 1 ]]; then
    python -m pip install "pip==26.3.1" "pip-tools==7.7.0"
    python -m piptools compile --quiet --allow-unsafe --no-strip-extras --generate-hashes --no-emit-index-url \
      --output-file=requirements.txt requirements.in
  fi
  python -m pip install --require-hashes --only-binary :all: -r requirements.txt

  if [[ ! -f .env ]]; then
    (umask 077
     set -C
     {
       python -c 'import secrets; print("SECRET_KEY=" + secrets.token_urlsafe(64))'
       sed '/^SECRET_KEY=/d' env.example
     } > .env)
  fi
}

start_local_services() {
  docker compose up -d --wait --wait-timeout 90 db redis
}

run_local_backend() {
  if [[ ${NO_RUN:-0} != 1 ]]; then
    exec python manage.py runserver "127.0.0.1:${RUNSERVER_PORT:-8000}"
  fi
}
