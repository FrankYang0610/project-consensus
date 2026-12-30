"""Shared review flow for teacher profiles and department decisions."""
import json
from pathlib import Path
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from core.catalog_sync import report_postprocess_failure
from core.management.catalog_plans import add_plan_arguments, validate_plan_options, write_plan_with_parents


def read_teacher_apply_plan(path):
    if path is None:
        return None
    plan = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(plan, dict) or not isinstance(plan.get("payload"), dict):
        raise CommandError("Reviewed teacher plan must be a JSON object with an object payload.")
    identities = plan["payload"].get("identity_state")
    if not isinstance(identities, dict):
        raise CommandError("Reviewed teacher plan requires an identity_state object.")
    try:
        for teacher_id in identities:
            UUID(teacher_id)
    except ValueError as exc:
        raise CommandError("Reviewed teacher plan contains an invalid teacher UUID.") from exc
    return plan


class TeacherPlanCommand(BaseCommand):
    """The two offline review commands differ only in their source, planner and summary."""

    source_help = None

    def add_arguments(self, parser):
        parser.add_argument("--source", type=Path, required=True, help=self.source_help)
        add_plan_arguments(parser, json_dest="json_output")

    def handle(self, *args, **options):
        validate_plan_options(options)
        try:
            reviewed = read_teacher_apply_plan(options["apply_plan"])
            report = self.sync(options["source"], options["database"], reviewed)
            if options["plan_out"]:
                write_plan_with_parents(options["plan_out"], report["plan"])
        except (OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        if options["json_output"]:
            self.stdout.write(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, default=str))
        else:
            summary = self.summary.format(**report["plan"]["payload"]["counts"])
            self.stdout.write(f"{report['mode']}: {summary}. Teachers created/deleted/merged: 0/0/0.")
        if options["apply"]:
            report_postprocess_failure(report["run_id"], report["postprocess_status"], report["postprocess_error"])
