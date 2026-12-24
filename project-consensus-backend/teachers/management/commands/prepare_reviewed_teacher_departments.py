from pathlib import Path
import json

from django.core.management.base import BaseCommand, CommandError

from teachers.services.teacher_department_review import prepare_reviewed_teacher_departments
from teachers.services.teacher_departments import DepartmentSyncError


class Command(BaseCommand):
    help = "Compile portable department decisions on existing adopted identities without database writes."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")
        parser.add_argument("--source", type=Path, required=True)
        parser.add_argument("--review", type=Path, required=True)
        parser.add_argument("--output-dir", type=Path, required=True)
        parser.add_argument("--json", action="store_true")

    def handle(self, *args, **options):
        try:
            result = prepare_reviewed_teacher_departments(options["source"], options["review"],
                                                         options["output_dir"], database=options["database"])
        except DepartmentSyncError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, ensure_ascii=False))
