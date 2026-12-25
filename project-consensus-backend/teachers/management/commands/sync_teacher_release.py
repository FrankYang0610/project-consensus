"""One preview and one transactional apply for a portable teacher update."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core.catalog_sync import report_postprocess_failure
from teachers.management.sync_plans import read_teacher_apply_plan
from teachers.services.teacher_release import read_release, write_private
from teachers.services.teacher_release_sync import sync_release


class Command(BaseCommand):
    help = "Preview or apply an offline teacher update. Never creates or deletes teachers."

    def add_arguments(self, parser):
        parser.add_argument("--source", type=Path, required=True)
        parser.add_argument("--expected-sha256", required=True, help="Approved SHA-256 of the complete JSON file.")
        parser.add_argument("--database", default="default")
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--dry-run", action="store_true")
        mode.add_argument("--apply", action="store_true")
        parser.add_argument("--plan-out", type=Path)
        parser.add_argument("--apply-plan", type=Path)
        parser.add_argument("--json", action="store_true")

    def handle(self, **options):
        if options["apply"] != bool(options["apply_plan"]) or (options["apply"] and options["plan_out"]):
            raise CommandError("Use --dry-run [--plan-out PATH] or --apply --apply-plan PATH")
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
