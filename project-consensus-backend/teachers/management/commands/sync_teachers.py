from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.catalog_sync import report_postprocess_failure
from teachers.management.sync_plans import read_teacher_apply_plan
from teachers.services.teacher_source import TeacherSyncError, load_teacher_source
from teachers.services.teacher_sync import synchronize_teachers


class Command(BaseCommand):
    help = "Preview or apply a reviewed teacher release; never creates or deletes teachers."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--source", required=True, type=Path, help="Immutable teacher manifest, version 1.")
        parser.add_argument("--database", default="default")
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true")
        mode.add_argument("--apply", action="store_true")
        parser.add_argument("--plan-out", type=Path)
        parser.add_argument("--apply-plan", type=Path)
        parser.add_argument("--json", dest="json_output", action="store_true")

    def handle(self, *args: object, **options: object) -> None:
        if options["apply"] and not options["apply_plan"]:
            raise CommandError("--apply requires --apply-plan generated on this database")
        if not options["apply"] and options["apply_plan"]:
            raise CommandError("--apply-plan is only accepted with --apply")
        if options["apply"] and options["plan_out"]:
            raise CommandError("--plan-out is only accepted in dry-run mode")
        try:
            reviewed = read_teacher_apply_plan(options["apply_plan"])
            source = load_teacher_source(options["source"])
            report = synchronize_teachers(source, database=str(options["database"]), reviewed_plan=reviewed)
            if options["plan_out"]:
                destination = options["plan_out"].expanduser().resolve()
                destination.parent.mkdir(parents=True, exist_ok=True)
                # A plan contains identifying source data and must stay private.
                import os
                descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    json.dump(report["plan"], stream, ensure_ascii=False, sort_keys=True, indent=2)
                    stream.write("\n")
        except (TeacherSyncError, OSError, ValueError) as error:
            raise CommandError(str(error)) from error
        if options["json_output"]:
            self.stdout.write(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, default=str))
        else:
            counts = report["plan"]["payload"]["counts"]
            self.stdout.write(f"{report['mode']}: {counts['teacher_updated']} existing teachers, {counts['fields_updated']} fields; "
                              f"{counts['deferred_records']} unresolved source records, {counts['field_conflicts']} field conflicts. "
                              "Teachers created/deleted/merged: 0/0/0.")
        if options["apply"]:
            report_postprocess_failure(report["run_id"], report["postprocess_status"], report["postprocess_error"])
