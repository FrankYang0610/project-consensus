"""Reviewed, additive teacher profile synchronization; never creates teachers."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import connections
from django.utils import timezone

from core.catalog_sync import (
    assert_reviewed_plan, begin_run, catalog_transaction, commit_cache, finalize_run, record_change,
)
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services.teacher_identity import TeacherSyncError
from teachers.services.teachers_stats import invalidate_teacher_directory

if TYPE_CHECKING:
    from teachers.services.teacher_source import TeacherSource


def build_teacher_plan(source: TeacherSource, *, database: str = "default") -> dict[str, Any]:
    """Load the roster matcher only when planning a local source review."""
    from teachers.services.teacher_matching import build_teacher_plan as match

    return match(source, database=database)


def lock_teachers(database, ids, *, nowait):
    """Lock only the reviewed teachers in a consistent order within the catalog transaction."""
    rows = Teacher.objects.using(database).filter(pk__in=ids).order_by("pk")
    if connections[database].vendor == "postgresql":
        rows = rows.select_for_update(no_key=True, nowait=nowait)
    else:
        rows = rows.select_for_update()
    return {str(teacher.pk): teacher for teacher in rows}


def synchronize_teachers(source: TeacherSource, *, database: str = "default", reviewed_plan: dict[str, Any] | None = None) -> dict[str, Any]:
    if reviewed_plan is None:
        return {"mode": "dry-run", "plan": build_teacher_plan(source, database=database)}
    with catalog_transaction(database, protect_teacher_identity=True):
        lock_ids = sorted(reviewed_plan.get("payload", {}).get("identity_state", {}))
        locked_teachers = lock_teachers(database, lock_ids, nowait=True)
        bindings = TeacherSourceBinding.objects.using(database).filter(
            namespace=source.namespace, binding_kind="profile").order_by("pk")
        bindings = bindings.select_for_update(no_key=True, nowait=True) if connections[database].vendor == "postgresql" else bindings.select_for_update()
        binding_ids = {
            (relation, context): pk
            for relation, context, pk in bindings.values_list("relation_key", "context_digest", "pk")
        }
        current = build_teacher_plan(source, database=database)
        assert_reviewed_plan(reviewed_plan, current)
        run = write_teacher_plan(current, locked_teachers, binding_ids, database)
    return teacher_apply_result(run, current, database)


def teacher_apply_result(run, current, database):
    run.refresh_from_db(using=database)
    return {"mode": "apply", "run_id": str(run.pk), "postprocess_status": run.postprocess_status,
            "postprocess_error": run.postprocess_error, "plan": current}


def write_teacher_plan(plan, locked_teachers, binding_ids, database):
    """Persist a verified plan within the caller's catalog transaction."""
    payload = plan["payload"]
    if plan["kind"] == "teacher_departments":
        if payload.get("bindings") or payload.get("observations") or any(
            change["after"].keys() != {"department"} for change in payload["changes"]
        ):
            raise TeacherSyncError("A department plan may only update the department field.")
    run = begin_run(plan["kind"], plan, database)
    for change in payload["changes"]:
        teacher = locked_teachers[change["teacher_id"]]
        for field, value in change["after"].items():
            setattr(teacher, field, value)
        teacher.updated_at = timezone.now()
        teacher.save(using=database, update_fields=[*change["after"], "updated_at"])
        record_change(run, "teachers.Teacher", str(teacher.pk), change["before"], change["after"], change["evidence"], database)
    for values in payload.get("bindings", []):
        binding = TeacherSourceBinding.objects.using(database).create(**values)
        binding_ids[binding.relation_key, binding.context_digest] = binding.pk
        record_change(run, "teachers.TeacherSourceBinding", str(binding.pk), {}, values, values["evidence"], database)
    for values in payload.get("observations", []):
        evidence = TeacherAppointmentEvidence.objects.using(database).create(
            binding_id=binding_ids[values["relation_key"], values["context_digest"]],
            source_sha256=values["source_sha256"],
            observation_digest=values["observation_digest"],
            observation=values["observation"],
        )
        record_change(run, "teachers.TeacherAppointmentEvidence", str(evidence.pk), {}, values, {"teacher_id": values["teacher_id"]}, database)
    finalize_run(run, payload["counts"], database)
    commit_cache(run, invalidate_teacher_directory, database)
    return run
