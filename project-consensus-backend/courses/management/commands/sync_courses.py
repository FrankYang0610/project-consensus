from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.catalog_sync import write_private
from core.management.catalog_plans import add_plan_arguments, validate_plan_options
from courses.services.course_release import unique_object
from courses.services.course_sync import (
    CourseSyncError,
    load_course_source,
    render_human_report,
    synchronize_courses,
)


def error_report(options, message):
    collision = message.startswith("Multiple existing courses match ")
    return {
        "mode": "apply" if options["apply"] else "dry-run",
        "source": {
            "path": str(Path(options["source"]).expanduser().resolve()),
            "expected_sha256": str(options["expected_sha256"]),
            "expected_records": int(options["expected_records"]),
        },
        "term": {"source": str(options["term"])},
        "counts": {"collisions": int(collision), "errors": 1},
        "collisions": [message] if collision else [],
        "errors": [message],
    }


class Command(BaseCommand):
    help = "Preview or apply one term from a reviewed course release."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--term", required=True, help="Academic term in YYYY1, YYYY2, or YYYY3 format.")
        parser.add_argument(
            "--source", type=Path, required=True,
            help="Reviewed course-update JSON under database/releases/.",
        )
        parser.add_argument("--expected-sha256", required=True, help="Expected SHA-256 of the complete source file.")
        parser.add_argument(
            "--expected-records", required=True, type=int,
            help="Expected raw record count for the selected term before deduplication.",
        )
        add_plan_arguments(parser, databases=tuple(settings.DATABASES), json_dest="json_output")
        for flag in ("--expect-course-created", "--expect-course-updated", "--expect-teacher-created"):
            parser.add_argument(flag, type=int, help="Reviewed dry-run count required by apply mode.")

    def handle(self, *args, **options):
        apply = options["apply"]
        counts = (options["expect_course_created"], options["expect_course_updated"], options["expect_teacher_created"])
        try:
            if apply and None in counts:
                raise CourseSyncError(
                    "--apply requires --expect-course-created, --expect-course-updated, and --expect-teacher-created."
                )
            if not apply and any(value is not None for value in counts):
                raise CourseSyncError("Reviewed expected counts are only valid with --apply.")
            validate_plan_options(options)
            reviewed = None
            if apply:
                reviewed = json.loads(options["apply_plan"].read_bytes(), object_pairs_hook=unique_object)
            source = load_course_source(
                source_path=options["source"],
                term=str(options["term"]),
                expected_sha256=str(options["expected_sha256"]),
                expected_records=int(options["expected_records"]),
            )
            plan = synchronize_courses(
                source,
                apply=apply,
                database=options["database"],
                reviewed=reviewed,
                expected_course_created=options["expect_course_created"],
                expected_course_updated=options["expect_course_updated"],
                expected_teacher_created=options["expect_teacher_created"],
            )
            if options["plan_out"]:
                write_private(options["plan_out"], plan.reviewed)
        except (CourseSyncError, OSError, UnicodeError, json.JSONDecodeError, CommandError) as error:
            if options["json_output"]:
                self.stdout.write(json.dumps(error_report(options, str(error)), ensure_ascii=False, indent=2, sort_keys=True))
            raise CommandError(str(error)) from error

        if options["json_output"]:
            self.stdout.write(json.dumps(plan.as_dict(), ensure_ascii=False, indent=2, sort_keys=True, default=str))
        else:
            self.stdout.write(render_human_report(plan))
