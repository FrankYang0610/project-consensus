from __future__ import annotations

import json
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from courses.models import Course
from courses.tests._fixtures import make_course_record, make_release, write_json_source
from teachers.models import Teacher


class SyncCoursesCommandTests(TestCase):
    def setUp(self) -> None:
        super().setUp()
        self._source_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._source_directory.cleanup)

    def write_source(self, records) -> tuple[Path, str]:
        return write_json_source(
            Path(self._source_directory.name) / "courses.json",
            make_release(records),
        )

    @staticmethod
    def base_arguments(path: Path, checksum: str) -> list[str]:
        return [
            "--term",
            "20253",
            "--source",
            str(path),
            "--expected-sha256",
            checksum,
            "--expected-records",
            "1",
        ]

    def test_default_json_mode_emits_one_document_without_writes(self) -> None:
        code = "ZZSYNC9401"
        teacher_name = "Sync Command Dry Run Instructor 7ad1"
        path, checksum = self.write_source(
            [make_course_record(subject_code=code, staff=(teacher_name,))]
        )
        stdout = StringIO()

        call_command(
            "sync_courses",
            *self.base_arguments(path, checksum),
            "--json",
            stdout=stdout,
        )

        report = json.loads(stdout.getvalue())
        self.assertEqual(report["mode"], "dry-run")
        self.assertEqual(report["counts"]["course_created"], 1)
        self.assertEqual(report["counts"]["teacher_created"], 1)
        self.assertFalse(Course.objects.filter(subject_code=code).exists())
        self.assertFalse(Teacher.objects.filter(name=teacher_name).exists())

    def test_apply_without_all_expected_counts_fails_before_source_work(self) -> None:
        missing_path = Path(self._source_directory.name) / "missing.json"
        arguments = self.base_arguments(missing_path, "0" * 64)

        with (
            mock.patch(
                "courses.management.commands.sync_courses.load_course_source"
            ) as load_source,
            mock.patch(
                "courses.management.commands.sync_courses.synchronize_courses"
            ) as synchronize,
        ):
            with self.assertRaisesRegex(
                CommandError,
                "--apply requires --expect-course-created",
            ):
                call_command(
                    "sync_courses",
                    *arguments,
                    "--apply",
                    "--expect-course-created",
                    "1",
                )

        load_source.assert_not_called()
        synchronize.assert_not_called()

    def test_apply_with_reviewed_counts_writes_and_emits_apply_json(self) -> None:
        code = "ZZSYNC9411"
        teacher_name = "Sync Command Apply Instructor 50be"
        path, checksum = self.write_source(
            [make_course_record(subject_code=code, staff=(teacher_name,))]
        )
        stdout = StringIO()
        plan = path.with_suffix(".plan")
        call_command(
            "sync_courses",
            *self.base_arguments(path, checksum),
            "--dry-run",
            "--plan-out",
            str(plan),
            stdout=StringIO(),
        )
        self.assertEqual(plan.stat().st_mode & 0o777, 0o600)

        call_command(
            "sync_courses",
            *self.base_arguments(path, checksum),
            "--apply",
            "--apply-plan",
            str(plan),
            "--expect-course-created",
            "1",
            "--expect-course-updated",
            "0",
            "--expect-teacher-created",
            "1",
            "--json",
            stdout=stdout,
        )

        report = json.loads(stdout.getvalue())
        self.assertEqual(report["mode"], "apply")
        self.assertEqual(report["counts"]["course_created"], 1)
        self.assertEqual(report["counts"]["course_updated"], 0)
        self.assertEqual(report["counts"]["teacher_created"], 1)
        course = Course.objects.get(subject_code=code)
        teacher = Teacher.objects.get(name=teacher_name)
        self.assertEqual(
            list(course.teachers.values_list("pk", flat=True)), [teacher.pk]
        )

    def test_json_validation_failure_is_structured_and_nonzero(self) -> None:
        invalid = make_course_record(subject_code="ZZSYNC9421", title="")
        path, checksum = self.write_source([invalid])
        stdout = StringIO()

        with self.assertRaises(CommandError):
            call_command(
                "sync_courses",
                *self.base_arguments(path, checksum),
                "--json",
                stdout=stdout,
            )

        report = json.loads(stdout.getvalue())
        self.assertEqual(report["mode"], "dry-run")
        self.assertEqual(report["counts"]["errors"], 1)
        self.assertEqual(report["collisions"], [])
        self.assertIn("Invalid or repeated subject", report["errors"][0])

    def test_source_is_required_and_raw_array_cannot_be_applied(self):
        with self.assertRaisesRegex(CommandError, "--source"):
            call_command("sync_courses", "--term", "20253", "--expected-sha256", "0" * 64,
                         "--expected-records", "1")
        path, sha = write_json_source(Path(self._source_directory.name) / "raw.json", [])
        plan, _ = write_json_source(path.with_suffix(".plan"), {})
        with self.assertRaisesRegex(CommandError, "reviewed course release"):
            call_command("sync_courses", *self.base_arguments(path, sha), "--apply", "--apply-plan", str(plan),
                         "--expect-course-created", "0", "--expect-course-updated", "0", "--expect-teacher-created", "0")
