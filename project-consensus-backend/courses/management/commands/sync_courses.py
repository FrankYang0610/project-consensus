from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.catalog_sync import write_private
from courses.services.course_release import unique_object
from courses.services.course_sync import (
    CourseSyncError,
    load_course_source,
    render_human_report,
    synchronize_courses,
)


class Command(BaseCommand):
    help = "Preview or apply one term from a reviewed release or raw catalog."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--term",
            required=True,
            help="Academic term in YYYY1, YYYY2, or YYYY3 format.",
        )
        parser.add_argument(
            "--source",
            type=Path,
            default=settings.BASE_DIR / "database" / "courses" / "courses.json",
            help="Reviewed release path. Defaults to the legacy raw catalog for comparison.",
        )
        parser.add_argument(
            "--expected-sha256",
            required=True,
            help="Expected SHA-256 of the complete source file.",
        )
        parser.add_argument(
            "--expected-records",
            required=True,
            type=int,
            help="Expected raw record count for the selected term before deduplication.",
        )
        parser.add_argument("--database", default="default", choices=tuple(settings.DATABASES))
        parser.add_argument(
            "--plan-out", type=Path, help="New private plan file for this database."
        )
        parser.add_argument("--apply-plan", type=Path, help="Reviewed file from --plan-out.")
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument(
            "--dry-run",
            action="store_true",
            help="Plan and report changes without writing (the default).",
        )
        mode.add_argument(
            "--apply",
            action="store_true",
            help="Apply the reviewed plan in one transaction.",
        )
        parser.add_argument(
            "--expect-course-created",
            type=int,
            help="Reviewed dry-run count required by apply mode.",
        )
        parser.add_argument(
            "--expect-course-updated",
            type=int,
            help="Reviewed dry-run count required by apply mode.",
        )
        parser.add_argument(
            "--expect-teacher-created",
            type=int,
            help="Reviewed dry-run count required by apply mode.",
        )
        parser.add_argument(
            "--json",
            dest="json_output",
            action="store_true",
            help="Emit one machine-readable JSON report instead of human output.",
        )

    def handle(self, *args: object, **options: object) -> None:
        apply = bool(options["apply"])
        expected_counts = (
            options["expect_course_created"],
            options["expect_course_updated"],
            options["expect_teacher_created"],
        )
        try:
            if apply and any(value is None for value in expected_counts):
                raise CourseSyncError(
                    "--apply requires --expect-course-created, "
                    "--expect-course-updated, and --expect-teacher-created."
                )
            if not apply and any(value is not None for value in expected_counts):
                raise CourseSyncError(
                    "Reviewed expected counts are only valid with --apply."
                )
            if apply != bool(options["apply_plan"]) or (apply and options["plan_out"]):
                raise CourseSyncError(
                    "Use --plan-out for preview and --apply --apply-plan for writes."
                )
            reviewed = None
            if apply:
                reviewed = json.loads(
                    options["apply_plan"].read_bytes(),
                    object_pairs_hook=unique_object,
                )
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
        except (
            CourseSyncError,
            OSError,
            UnicodeError,
            json.JSONDecodeError,
            CommandError,
        ) as error:
            if options["json_output"]:
                message = str(error)
                is_collision = message.startswith("Multiple existing courses match ")
                self.stdout.write(
                    json.dumps(
                        {
                            "mode": "apply" if apply else "dry-run",
                            "source": {
                                "path": str(
                                    Path(options["source"]).expanduser().resolve()
                                ),
                                "expected_sha256": str(options["expected_sha256"]),
                                "expected_records": int(options["expected_records"]),
                            },
                            "term": {"source": str(options["term"])},
                            "counts": {
                                "collisions": int(is_collision),
                                "errors": 1,
                            },
                            "collisions": [message] if is_collision else [],
                            "errors": [message],
                        },
                        ensure_ascii=False,
                        indent=2,
                        sort_keys=True,
                    )
                )
            raise CommandError(str(error)) from error

        if options["json_output"]:
            self.stdout.write(
                json.dumps(
                    plan.as_dict(),
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                    default=str,
                )
            )
            return
        self.stdout.write(render_human_report(plan))
