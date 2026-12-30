"""One preview and one transactional apply for a portable teacher update."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core.catalog_sync import report_postprocess_failure, write_private
from core.management.catalog_plans import add_plan_arguments, validate_plan_options
from teachers.management.sync_plans import read_teacher_apply_plan
from teachers.services.teacher_release import read_release
from teachers.services.teacher_release_sync import sync_release


class Command(BaseCommand):
    help = "Preview or apply an offline teacher update. Never creates or deletes teachers."

    def add_arguments(self, parser):
        parser.add_argument("--source", type=Path, required=True)
        parser.add_argument("--expected-sha256", required=True, help="Approved SHA-256 of the complete JSON file.")
        add_plan_arguments(parser, require_mode=True)

    def handle(self, **options):
        validate_plan_options(options)
        try:
            reviewed = read_teacher_apply_plan(options["apply_plan"])
            data, sha = read_release(options["source"], options["expected_sha256"])
            plan, runs = sync_release(data, sha, options["database"], reviewed)
            if options["plan_out"]:
                write_private(options["plan_out"], plan)
        except (OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        mode = "apply" if options["apply"] else "dry-run"
        report = {"mode": mode, "source": plan["source"], "fingerprint": plan["fingerprint"],
                  "counts": plan["payload"]["counts"], "runs": [
                      {"kind": r.kind, "run_id": str(r.pk), "postprocess_status": r.postprocess_status} for r in runs]}
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2 if options["json"] else None))
        for run in runs:
            report_postprocess_failure(run.pk, run.postprocess_status, run.postprocess_error)
