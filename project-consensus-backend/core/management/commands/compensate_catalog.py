import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core.catalog_sync import apply_compensation, compensation_plan, ensure_catalog_ready, report_postprocess_failure
from core.management.catalog_plans import add_plan_arguments, validate_plan_options, write_plan_with_parents


class Command(BaseCommand):
    help = "Preview/apply conditional field compensation, preserving user data and later directory edits."

    def add_arguments(self, parser):
        parser.add_argument("--run", required=True)
        add_plan_arguments(parser)

    def handle(self, *args, **options):
        validate_plan_options(options)
        database = options["database"]
        ensure_catalog_ready(database)
        if options["apply"]:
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
                try:
                    write_plan_with_parents(options["plan_out"], report)
                except OSError as exc:
                    raise CommandError(f"Cannot create new compensation plan ({type(exc).__name__}); existing plans are never replaced") from exc
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
        if options["apply"]:
            report_postprocess_failure(result.pk, result.postprocess_status, result.postprocess_error)
