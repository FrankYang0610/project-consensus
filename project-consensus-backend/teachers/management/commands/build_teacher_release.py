"""Produce a single portable update on a reviewed rehearsal database."""
import json
from pathlib import Path
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from teachers.services.teacher_release import write_release
from teachers.services.teacher_release_export import build_release


class Command(BaseCommand):
    help = "Export completed local teacher runs against the original catalog_verify snapshot."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")
        parser.add_argument("--baseline", type=Path, required=True)
        parser.add_argument("--run", action="append", type=UUID, required=True)
        parser.add_argument("--release", required=True)
        parser.add_argument("--output", type=Path, required=True)

    def handle(self, **options):
        try:
            baseline = json.loads(options["baseline"].read_bytes())
            data = build_release(baseline, options["run"], options["release"], options["database"])
            checksum = write_release(data, options["output"])
        except (OSError, ValueError, KeyError) as exc:
            raise CommandError(f"Cannot export teacher release: {exc}") from exc
        self.stdout.write(json.dumps({"release": data["release"], "teachers": len(data["teachers"]),
                                      "sha256": checksum, "database_written": False}))
