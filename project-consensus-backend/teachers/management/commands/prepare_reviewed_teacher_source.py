"""Translate a portable reviewed source into private target-specific decisions."""
import json
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from teachers.services.teacher_review import prepare_reviewed_teacher_source
from teachers.services.teacher_source import TeacherSyncError


class Command(BaseCommand):
    help = "Resolve portable reviewed teacher evidence on this database without writing business data."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")
        parser.add_argument("--source", type=Path, required=True)
        parser.add_argument("--review", type=Path, required=True)
        parser.add_argument("--output-dir", type=Path, required=True)
        parser.add_argument("--json", action="store_true")

    def handle(self, *args, **options):
        try:
            result = prepare_reviewed_teacher_source(options["source"], options["review"], options["output_dir"], database=options["database"])
        except TeacherSyncError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(json.dumps(result, ensure_ascii=False))
