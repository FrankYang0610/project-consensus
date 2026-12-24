"""Verify the local Docker and PostgreSQL targets before dev-reset removes volumes."""
import json
import os
import subprocess

from django.conf import settings


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    endpoint = subprocess.check_output(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], text=True
    ).strip()
    if not os.environ.get("DOCKER_CONTEXT"):
        endpoint = os.environ.get("DOCKER_HOST") or endpoint
    if not endpoint.startswith(("unix://", "npipe://")):
        raise SystemExit("dev-reset requires a local Docker socket.")

    compose = json.loads(subprocess.check_output(["docker", "compose", "config", "--format", "json", "db"]))
    service = compose["services"]["db"]
    port = next(p["published"] for p in service["ports"] if p["target"] == 5432)
    db = settings.DATABASES["default"]
    if (db["HOST"] not in {"127.0.0.1", "localhost"} or str(db["PORT"] or 5432) != str(port)
            or db["NAME"] != service["environment"]["POSTGRES_DB"]):
        raise SystemExit("DATABASE_URL must point to this local Compose database. No volumes removed.")


if __name__ == "__main__":
    main()
