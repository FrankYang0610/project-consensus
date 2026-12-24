import json
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from core.catalog_sync import apply_compensation, compensation_plan, ensure_catalog_ready, report_postprocess_failure


class Command(BaseCommand):
    help = "Preview/apply conditional field compensation, preserving user data and later directory edits."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")
        parser.add_argument("--run", required=True)
        parser.add_argument("--plan-out")
        parser.add_argument("--apply-plan")
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true")
        mode.add_argument("--apply", action="store_true")
        parser.add_argument("--json", action="store_true")

    def handle(self, *args, **options):
        if options["apply_plan"] and not options["apply"]:
            raise CommandError("--apply-plan requires --apply; it cannot be ignored during preview")
        if options["apply"] and options["plan_out"]:
            raise CommandError("--apply cannot write a new preview plan")
        database = options["database"]
        ensure_catalog_ready(database)
        if options["apply"]:
            if not options["apply_plan"]:
                raise CommandError("--apply requires --apply-plan")
            try:
                reviewed = json.loads(Path(options["apply_plan"]).read_text())
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise CommandError(f"Cannot read compensation plan ({type(exc).__name__})") from exc
            result = apply_compensation(options["run"], reviewed, database)
            report = {"run_id": str(result.pk), "counts": result.counts, "postprocess_status": result.postprocess_status,
                      "postprocess_error": result.postprocess_error}
        else:
            report = compensation_plan(options["run"], database)
            if options["plan_out"]:
                path = Path(options["plan_out"]).expanduser().resolve()
                path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                except OSError as exc:
                    raise CommandError(f"Cannot create new compensation plan ({type(exc).__name__}); existing plans are never replaced") from exc
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    json.dump(report, stream, ensure_ascii=False, indent=2)
                    stream.write("\n")
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
        if options["apply"]:
            report_postprocess_failure(result.pk, result.postprocess_status, result.postprocess_error)
