"""Shared options for catalog previews and target-specific reviewed plans."""
from pathlib import Path

from django.core.management.base import CommandError

from core.catalog_sync import write_private


def add_plan_arguments(parser, *, require_mode=False, json_dest="json", databases=None):
    parser.add_argument("--database", default="default", choices=databases)
    parser.add_argument("--plan-out", type=Path, help="New private plan file for this database.")
    parser.add_argument("--apply-plan", type=Path, help="Reviewed file from --plan-out.")
    mode = parser.add_mutually_exclusive_group(required=require_mode)
    mode.add_argument("--dry-run", action="store_true", help="Preview changes without writing.")
    mode.add_argument("--apply", action="store_true", help="Apply the reviewed plan in one transaction.")
    parser.add_argument("--json", dest=json_dest, action="store_true", help="Emit a JSON report.")


def validate_plan_options(options):
    if options["apply_plan"] and not options["apply"]:
        raise CommandError("--apply-plan requires --apply; it cannot be ignored during preview")
    if options["apply"] and options["plan_out"]:
        raise CommandError("--apply cannot write a new preview plan")
    if options["apply"] and not options["apply_plan"]:
        raise CommandError("--apply requires --apply-plan generated on this database")


def write_plan_with_parents(path, plan):
    """The local review and compensation commands accept a new output directory."""
    destination = Path(path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    write_private(destination, plan)
