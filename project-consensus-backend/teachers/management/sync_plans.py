"""Read a teacher CLI plan before its identity keys are used for row locks."""
import json
from pathlib import Path
from uuid import UUID

from django.core.management.base import CommandError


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
