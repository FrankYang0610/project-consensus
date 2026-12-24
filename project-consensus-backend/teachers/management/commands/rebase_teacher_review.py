"""Publish a new target review from the original A input and applied B/C runs."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from teachers.services.teacher_review_rebase import rebase_teacher_departments, rebase_teacher_review
from teachers.services.teacher_source import TeacherSyncError


class Command(BaseCommand):
    help = "Verify an applied identity/department chain and publish a new profile source without business writes."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")
        parser.add_argument("--source", required=True, type=Path)
        parser.add_argument("--review", required=True, type=Path)
        parser.add_argument("--baseline-manifest", required=True, type=Path)
        parser.add_argument("--identity-supplement-run")
        parser.add_argument("--departments-only", action="store_true")
        parser.add_argument("--baseline-run")
        parser.add_argument("--department-source", type=Path)
        parser.add_argument("--department-run", required=True)
        parser.add_argument("--output-dir", required=True, type=Path)
        parser.add_argument("--json", action="store_true")

    def handle(self, *args, **options):
        if options["departments_only"]:
            if options["identity_supplement_run"] or not options["baseline_run"] or not options["department_source"]:
                raise CommandError("--departments-only requires --baseline-run and --department-source; it cannot use --identity-supplement-run")
        elif not options["identity_supplement_run"] or options["baseline_run"] or options["department_source"]:
            raise CommandError("A/B/C mode requires --identity-supplement-run; --baseline-run and --department-source require --departments-only")
        try:
            if options["departments_only"]:
                result = rebase_teacher_departments(
                    options["source"], options["review"], options["baseline_run"], options["baseline_manifest"],
                    options["department_run"], options["department_source"], options["output_dir"], database=options["database"])
            else:
                result = rebase_teacher_review(options["source"], options["review"], options["baseline_manifest"],
                                              options["identity_supplement_run"], options["department_run"],
                                              options["output_dir"], database=options["database"])
        except TeacherSyncError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, ensure_ascii=False))
