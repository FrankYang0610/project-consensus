import json
from pathlib import Path
from uuid import UUID

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.catalog_sync import write_private
from courses.services.course_history import repair_history
from courses.services.course_release import CourseSyncError, unique_object


class Command(BaseCommand):
    help = "Preview or apply the reviewed historical instructor corrections before term imports."

    def add_arguments(self, parser):
        parser.add_argument("--source", type=Path, required=True)
        parser.add_argument("--expected-sha256", required=True)
        parser.add_argument("--database", choices=tuple(settings.DATABASES), default="default")
        parser.add_argument("--plan-out", type=Path)
        parser.add_argument("--apply-plan", type=Path)
        parser.add_argument(
            "--approve-active", action="append", type=UUID, default=[], metavar="COURSE_UUID",
            help="Approve one reviewed historical roster and refresh teacher scores. Repeat per course.",
        )
        parser.add_argument("--json", action="store_true")
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true")
        mode.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        apply = options["apply"]
        if apply != bool(options["apply_plan"]) or (apply and options["plan_out"]):
            raise CommandError("Use --plan-out to preview, or --apply --apply-plan to write.")
        try:
            reviewed = None
            if apply:
                reviewed = json.loads(options["apply_plan"].read_bytes(), object_pairs_hook=unique_object)
                if not isinstance(reviewed, dict):
                    raise CommandError("Expected a reviewed plan object.")
            report = repair_history(
                options["source"], options["expected_sha256"],
                database=options["database"], reviewed=reviewed, approve_active=options["approve_active"],
            )
            if "payload" in report:
                if options["plan_out"]:
                    write_private(options["plan_out"], report)
                report = {"fingerprint": report["fingerprint"], **report["payload"]}
        except (CourseSyncError, OSError, ValueError) as error:
            raise CommandError(str(error)) from error
        if options["json"]:
            self.stdout.write(json.dumps(report, ensure_ascii=False, sort_keys=True))
        elif "already_applied" in report:
            self.stdout.write(f"Previously processed by {report['already_applied']}. No writes.")
        else:
            counts = report["counts"]
            self.stdout.write(
                f"{report.get('run_id', 'Preview')} | courses {counts['course_updated']} | "
                f"new teachers {counts['teacher_created']} | already correct {counts['already_correct']} | "
                f"skipped {counts['skipped']}"
            )
            if counts.get("courses_consolidated"):
                self.stdout.write(
                    f"Retained old links: {counts['courses_consolidated']} | "
                    f"additional terms: {counts['terms_transferred']}"
                )
            if counts.get("active_courses"):
                self.stdout.write(
                    f"Approved courses with reviews: {counts['active_courses']} | "
                    f"teacher ratings changed: {counts['ratings_updated']}"
                )
            for item in report.get("skipped", []):
                self.stdout.write(f"{item['code']} [{item['index']}] {item['reason']} {item.get('course_id', '')}")
