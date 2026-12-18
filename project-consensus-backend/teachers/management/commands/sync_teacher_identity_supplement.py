"""Apply finite evidence additions; never writes Teacher or Course rows."""
import json
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from teachers.management.sync_plans import read_teacher_apply_plan
from teachers.services.teacher_identity_supplement import load_identity_supplement_package, synchronize_identity_supplement
from teachers.services.teacher_source import TeacherSyncError


class Command(BaseCommand):
    help = "Preview/apply finite identity and appointment evidence against an applied teacher baseline. No profile writes."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")
        parser.add_argument("--package", required=True, type=Path)
        parser.add_argument("--baseline-run", required=True)
        parser.add_argument("--baseline-manifest", required=True, type=Path)
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true")
        mode.add_argument("--apply", action="store_true")
        parser.add_argument("--plan-out", type=Path)
        parser.add_argument("--apply-plan", type=Path)
        parser.add_argument("--json", dest="json_output", action="store_true")

    def handle(self, *args, **options):
        if options["apply"] and not options["apply_plan"]:
            raise CommandError("--apply requires --apply-plan generated on this database.")
        if not options["apply"] and options["apply_plan"] or options["apply"] and options["plan_out"]:
            raise CommandError("Plan input/output does not match dry-run/apply mode.")
        try:
            reviewed = read_teacher_apply_plan(options["apply_plan"])
            package = load_identity_supplement_package(options["package"])
            result = synchronize_identity_supplement(package, options["baseline_run"], options["baseline_manifest"],
                        database=options["database"], reviewed_plan=reviewed)
            if options["plan_out"]:
                path = options["plan_out"].expanduser().resolve()
                path.parent.mkdir(parents=True, exist_ok=True)
                descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    json.dump(result["plan"], stream, ensure_ascii=False, sort_keys=True, indent=2)
                    stream.write("\n")
        except (TeacherSyncError, OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        if options["json_output"]:
            self.stdout.write(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
        else:
            counts = result["plan"]["payload"]["counts"]
            self.stdout.write(f"{result['mode']}: {counts['approved_contexts']} finite contexts, "
                f"{counts['bindings_created']} bindings, {counts['observations_created']} observations. Teacher/profile writes: 0.")
