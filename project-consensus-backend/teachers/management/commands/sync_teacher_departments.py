from __future__ import annotations

import json
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core.catalog_sync import report_postprocess_failure
from teachers.management.sync_plans import read_teacher_apply_plan
from teachers.services.teacher_departments import DepartmentSyncError, load_department_source, synchronize_departments


class Command(BaseCommand):
    help = "Preview/apply reviewed department-only corrections; preserves teacher UUID/name/email and courses."

    def add_arguments(self, parser):
        parser.add_argument("--source", type=Path, required=True)
        parser.add_argument("--database", default="default")
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true")
        mode.add_argument("--apply", action="store_true")
        parser.add_argument("--plan-out", type=Path)
        parser.add_argument("--apply-plan", type=Path)
        parser.add_argument("--json", dest="json_output", action="store_true")

    def handle(self, *args, **options):
        if options["apply"] and not options["apply_plan"]:
            raise CommandError("--apply requires --apply-plan generated on this database")
        if options["apply_plan"] and not options["apply"]:
            raise CommandError("--apply-plan requires --apply")
        if options["apply"] and options["plan_out"]:
            raise CommandError("--apply cannot write a new preview plan")
        try:
            reviewed = read_teacher_apply_plan(options["apply_plan"])
            source = load_department_source(options["source"])
            report = synchronize_departments(source, database=options["database"], reviewed_plan=reviewed)
            if options["plan_out"]:
                path = options["plan_out"].expanduser().resolve()
                path.parent.mkdir(parents=True, exist_ok=True)
                descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    json.dump(report["plan"], stream, ensure_ascii=False, sort_keys=True, indent=2)
                    stream.write("\n")
        except (DepartmentSyncError, OSError, ValueError, UnicodeError) as exc:
            raise CommandError(str(exc)) from exc
        if options["json_output"]:
            self.stdout.write(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
        else:
            counts = report["plan"]["payload"]["counts"]
            self.stdout.write(f"{report['mode']}: {counts['teacher_updated']} departments updated; {counts['teacher_unchanged']} unchanged. Teachers created/deleted/merged: 0/0/0.")
        if options["apply"]:
            report_postprocess_failure(report["run_id"], report["postprocess_status"], report["postprocess_error"])
