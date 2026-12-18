"""Reviewed department-only corrections for already bound teacher UUIDs.

This entrance never changes profile identity, source bindings or course links.
All official acquisition and department selection happen before this command.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Any
import uuid

from django.core.exceptions import ValidationError
from django.db import connections
from django.utils import timezone

from core.catalog_sync import (
    assert_reviewed_plan, begin_run, catalog_transaction, commit_cache,
    content_hash, database_identity, ensure_catalog_ready, finalize_run, record_change, seal_plan,
)
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services.teachers_stats import invalidate_teacher_directory


KIND = "teacher_departments"
SOURCE_KEYS = frozenset({"version", "release", "source_commit", "authority_files", "decisions"})
DECISION_KEYS = frozenset({
    "teacher_id", "expected_name", "expected_email", "before_department",
    "selected_department", "candidate_departments", "reason", "binding_refs", "evidence",
})
SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class DepartmentSyncError(ValueError):
    pass


def _string(value, label, *, nonempty=False):
    if not isinstance(value, str) or (nonempty and (not value.strip() or value != value.strip())):
        raise DepartmentSyncError(f"{label} requires {'a nonempty normalized' if nonempty else 'a'} string")
    return value


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class DepartmentSource:
    path: Path
    manifest_sha256: str
    release: str
    source_commit: str
    authority_files: tuple[dict[str, Any], ...]
    decisions: tuple[dict[str, Any], ...]
    compiled_database_identity: str | None = None
    adoption_state: dict[str, Any] | None = None
    source_version: int = 1

    def verify(self):
        try:
            if _sha256(self.path) != self.manifest_sha256:
                raise DepartmentSyncError("Department source changed after loading")
            for authority in self.authority_files:
                if _sha256(Path(authority["path"])) != authority["sha256"]:
                    raise DepartmentSyncError(f"Department authority hash differs: {authority['path']}")
        except OSError as exc:
            raise DepartmentSyncError(f"Cannot verify fixed department input ({type(exc).__name__})") from exc

    def metadata(self):
        result = {"release": self.release, "source_commit": self.source_commit,
                "manifest_sha256": self.manifest_sha256,
                "authority_files": list(self.authority_files), "decisions": len(self.decisions)}
        if self.compiled_database_identity is not None:
            result["compiled_for_database_identity"] = self.compiled_database_identity
        return result


def load_department_source(path) -> DepartmentSource:
    path = Path(path).expanduser().resolve()
    try:
        content = path.read_bytes()
        raw = json.loads(content)
    except (OSError, ValueError, UnicodeError) as exc:
        raise DepartmentSyncError(f"Cannot read department source ({type(exc).__name__})") from exc
    if not isinstance(raw, dict) or type(raw.get("version")) is not int or raw["version"] not in (1, 2, 3):
        raise DepartmentSyncError("Department source requires exact version 1, 2 or 3 schema")
    keys = SOURCE_KEYS if raw["version"] == 1 else SOURCE_KEYS | {"compiled_for_database_identity"}
    if raw["version"] == 3:
        keys |= {"adoption_state", "portable_review_sha256"}
    if set(raw) != keys:
        raise DepartmentSyncError("Department source contains missing or unknown fields")
    compiled_identity = None
    if raw["version"] >= 2:
        compiled_identity = _string(raw["compiled_for_database_identity"], "compiled_for_database_identity", nonempty=True)
    release = _string(raw["release"], "release", nonempty=True)
    commit = _string(raw["source_commit"], "source_commit", nonempty=True)
    authorities = raw["authority_files"]
    if not isinstance(authorities, list) or not authorities:
        raise DepartmentSyncError("Department source requires fixed authority files")
    paths = set()
    for item in authorities:
        if not isinstance(item, dict) or set(item) != {"path", "sha256"}:
            raise DepartmentSyncError("Authority requires exact path/sha256")
        name = _string(item["path"], "authority path", nonempty=True)
        if raw["version"] == 3:
            from teachers.services.teacher_department_evidence import safe_package_file, DepartmentEvidenceError
            try:
                resolved = safe_package_file(path.parent, name)
            except DepartmentEvidenceError as exc:
                raise DepartmentSyncError(str(exc)) from exc
        else:
            if not Path(name).is_absolute():
                raise DepartmentSyncError("Authority paths must be absolute and unique with SHA256")
            resolved = Path(name)
        if name in paths or not isinstance(item["sha256"], str) or not SHA256.fullmatch(item["sha256"]):
            raise DepartmentSyncError("Authority paths must be unique with SHA256")
        paths.add(name)
        item["path"] = str(resolved)
    rows = raw["decisions"]
    if not isinstance(rows, list) or not rows:
        raise DepartmentSyncError("Department source requires reviewed decisions")
    teacher_ids = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != DECISION_KEYS:
            raise DepartmentSyncError("Department decision contains missing or unknown fields")
        value = _string(row["teacher_id"], "teacher_id", nonempty=True)
        try:
            parsed_id = str(uuid.UUID(value))
        except ValueError as exc:
            raise DepartmentSyncError("Invalid teacher UUID") from exc
        if parsed_id != value or value in teacher_ids:
            raise DepartmentSyncError("Teacher UUID must be canonical and unique")
        teacher_ids.add(value)
        for name in ("expected_name", "expected_email", "before_department"):
            _string(row[name], name)
        selected = _string(row["selected_department"], "selected_department", nonempty=True)
        if len(selected) > Teacher._meta.get_field("department").max_length:
            raise DepartmentSyncError("Selected department exceeds database field capacity")
        _string(row["reason"], "reason", nonempty=True)
        candidates = row["candidate_departments"]
        if not isinstance(candidates, list) or not candidates or any(not isinstance(v, str) or not v.strip() or v != v.strip() for v in candidates) or len(set(candidates)) != len(candidates):
            raise DepartmentSyncError("Candidate departments require distinct nonempty strings")
        evidence = row["evidence"]
        if not isinstance(evidence, dict) or not evidence:
            raise DepartmentSyncError("Every department decision requires evidence")
        if selected not in candidates and evidence.get("explicit_selected_department") != selected:
            raise DepartmentSyncError("Selected department is not a reviewed candidate or explicit personal-page value")
        refs = row["binding_refs"]
        if not isinstance(refs, list) or not refs:
            raise DepartmentSyncError("Every department decision requires existing source bindings")
        seen_refs = set()
        for ref in refs:
            if not isinstance(ref, dict) or set(ref) != {"namespace", "relation_key", "context_digest"}:
                raise DepartmentSyncError("Binding reference requires exact namespace/relation_key/context_digest")
            for name in ("namespace", "relation_key", "context_digest"):
                _string(ref[name], name, nonempty=True)
            if not SHA256.fullmatch(ref["context_digest"]):
                raise DepartmentSyncError("Binding context digest must be SHA256")
            key = (ref["namespace"], ref["relation_key"], ref["context_digest"])
            if key in seen_refs:
                raise DepartmentSyncError("Duplicate binding reference")
            seen_refs.add(key)
    adoption = raw.get("adoption_state")
    if raw["version"] == 3:
        from teachers.services.teacher_department_evidence import verify_department_evidence, DepartmentEvidenceError
        try:
            verify_department_evidence(path.parent, expected_review_sha256=raw["portable_review_sha256"],
                                       authority_files=json.loads(content)["authority_files"])
        except DepartmentEvidenceError as exc:
            raise DepartmentSyncError(str(exc)) from exc
        _validate_adoption_state(adoption, teacher_ids)
        archived = json.loads((path.parent / "review.json").read_bytes())
        original_decisions = archived.get("decisions")
        if not isinstance(original_decisions, list) or any(not isinstance(row, dict) for row in original_decisions):
            raise DepartmentSyncError("Archived review lacks original department decisions")
        expected = Counter(content_hash({k: v for k, v in row.items() if k not in {"decision_id", "source_selectors"}})
                           for row in original_decisions)
        actual = Counter(content_hash({k: v for k, v in row.items() if k != "teacher_id"}) for row in rows)
        if actual != expected:
            raise DepartmentSyncError("Compiled department decisions differ from the original reviewed decisions")
        bound_targets = {(b["namespace"], b["relation_key"], b["context_digest"]): b["teacher_id"]
                         for b in adoption["bindings"]}
        for row in rows:
            if any(bound_targets.get((ref["namespace"], ref["relation_key"], ref["context_digest"])) != row["teacher_id"]
                   for ref in row["binding_refs"]):
                raise DepartmentSyncError("Compiled decision binding references differ from the sealed target")
    source = DepartmentSource(path, hashlib.sha256(content).hexdigest(), release, commit,
                              tuple(authorities), tuple(rows), compiled_identity, adoption, raw["version"])
    source.verify()
    return source


def department_adoption_state(teacher_ids, *, database="default"):
    """Seal every related profile binding/observation, including extra contexts.

    Identity and evidence values matter; audit timestamps do not. Rows outside
    the target set and user review/aggregate fields are deliberately excluded.
    """
    bindings = list(TeacherSourceBinding.objects.using(database).filter(
        binding_kind="profile", teacher_id__in=teacher_ids).order_by("pk").values(
            "id", "namespace", "relation_key", "binding_kind", "context_digest", "teacher_id", "evidence"))
    observations = list(TeacherAppointmentEvidence.objects.using(database).filter(
        binding_id__in=[b["id"] for b in bindings]).order_by("pk").values(
            "id", "binding_id", "source_sha256", "observation_digest", "observation"))
    for row in bindings:
        row["id"], row["teacher_id"] = str(row["id"]), str(row["teacher_id"])
    for row in observations:
        row["id"], row["binding_id"] = str(row["id"]), str(row["binding_id"])
    return {"bindings": bindings, "observations": observations}


def _validate_adoption_state(state, teacher_ids):
    if not isinstance(state, dict) or set(state) != {"bindings", "observations"}:
        raise DepartmentSyncError("Compiled department source lacks complete adoption state")
    binding_keys = {"id", "namespace", "relation_key", "binding_kind", "context_digest", "teacher_id", "evidence"}
    observation_keys = {"id", "binding_id", "source_sha256", "observation_digest", "observation"}
    binding_ids = set()
    for field, keys in (("bindings", binding_keys), ("observations", observation_keys)):
        rows = state[field]
        if not isinstance(rows, list):
            raise DepartmentSyncError("Compiled adoption rows require lists")
        ids = []
        for row in rows:
            if not isinstance(row, dict) or set(row) != keys:
                raise DepartmentSyncError("Compiled adoption row schema differs")
            try:
                for name in ("id", "teacher_id" if field == "bindings" else "binding_id"):
                    if str(uuid.UUID(row[name])) != row[name]:
                        raise ValueError
            except (ValueError, TypeError, AttributeError) as exc:
                raise DepartmentSyncError("Compiled adoption UUID is invalid") from exc
            ids.append(row["id"])
            if field == "bindings":
                if row["teacher_id"] not in teacher_ids or row["binding_kind"] != "profile" or not isinstance(row["evidence"], dict):
                    raise DepartmentSyncError("Compiled binding is outside the reviewed target scope")
                for name in ("namespace", "relation_key", "context_digest"):
                    _string(row[name], name, nonempty=True)
                if not SHA256.fullmatch(row["context_digest"]):
                    raise DepartmentSyncError("Compiled binding context digest is invalid")
                binding_ids.add(row["id"])
            else:
                if row["binding_id"] not in binding_ids or not isinstance(row["observation"], dict):
                    raise DepartmentSyncError("Compiled observation has no reviewed binding")
                for name in ("source_sha256", "observation_digest"):
                    if not isinstance(row[name], str) or not SHA256.fullmatch(row[name]):
                        raise DepartmentSyncError("Compiled observation SHA256 is invalid")
                from teachers.services.teacher_source import digest
                if digest(row["observation"]) != row["observation_digest"]:
                    raise DepartmentSyncError("Compiled observation content/digest differs")
        if ids != sorted(set(ids)):
            raise DepartmentSyncError("Compiled adoption rows must have distinct ordered UUIDs")
    if {b["teacher_id"] for b in state["bindings"]} != teacher_ids:
        raise DepartmentSyncError("Compiled adoption state does not cover every target")


def build_department_plan(source: DepartmentSource, *, database="default"):
    source.verify()
    ensure_catalog_ready(database)
    if source.compiled_database_identity is not None and source.compiled_database_identity != database_identity(database):
        raise DepartmentSyncError("Department source was compiled for another database; compile its portable review on this target")
    ids = [row["teacher_id"] for row in source.decisions]
    teachers = {str(t.pk): t for t in Teacher.objects.using(database).filter(pk__in=ids).order_by("pk")}
    missing = set(ids) - set(teachers)
    if missing:
        raise DepartmentSyncError(f"Department targets do not exist: {', '.join(sorted(missing))}")
    bindings = {(b.namespace, b.relation_key, b.context_digest): str(b.teacher_id)
                for b in TeacherSourceBinding.objects.using(database).filter(binding_kind="profile", teacher_id__in=ids)}
    adoption = department_adoption_state(ids, database=database)
    if source.adoption_state is not None and adoption != source.adoption_state:
        raise DepartmentSyncError("Compiled department adoption state drift: recompile and review all adopted contexts")
    changes, states = [], {}
    for decision in sorted(source.decisions, key=lambda row: row["teacher_id"]):
        teacher = teachers[decision["teacher_id"]]
        if (teacher.name, teacher.email) != (decision["expected_name"], decision["expected_email"]):
            raise DepartmentSyncError(f"Teacher name/email drift: {teacher.pk}")
        selected = decision["selected_department"]
        if teacher.department not in (decision["before_department"], selected):
            raise DepartmentSyncError(f"Teacher department drift: {teacher.pk}")
        for ref in decision["binding_refs"]:
            if bindings.get((ref["namespace"], ref["relation_key"], ref["context_digest"])) != str(teacher.pk):
                raise DepartmentSyncError(f"Source binding differs or is absent: {teacher.pk}")
        try:
            Teacher._meta.get_field("department").clean(selected, teacher)
        except ValidationError as exc:
            raise DepartmentSyncError(f"Invalid department for {teacher.pk}: {exc.messages}") from exc
        states[str(teacher.pk)] = {"name": teacher.name, "email": teacher.email, "department": teacher.department,
                                  "binding_refs": decision["binding_refs"]}
        if teacher.department != selected:
            changes.append({"teacher_id": str(teacher.pk), "before": {"department": teacher.department},
                            "after": {"department": selected}, "evidence": {
                                "candidate_departments": decision["candidate_departments"],
                                "reason": decision["reason"], "binding_refs": decision["binding_refs"],
                                "official": decision["evidence"], "source_manifest_sha256": source.manifest_sha256}})
    counts = {"source_decisions": len(source.decisions), "matched_teachers": len(teachers),
              "teacher_updated": len(changes), "fields_updated": len(changes),
              "teacher_unchanged": len(teachers) - len(changes),
              "teacher_created": 0, "teacher_deleted": 0, "teacher_merged": 0}
    return seal_plan(KIND, database, source.metadata(), {"changes": changes, "identity_state": states, "adoption_state": adoption, "counts": counts})


def synchronize_departments(source: DepartmentSource, *, database="default", reviewed_plan=None):
    if reviewed_plan is None:
        return {"mode": "dry-run", "plan": build_department_plan(source, database=database)}
    with catalog_transaction(database):
        if connections[database].vendor == "postgresql":
            # Row locks cannot guard absent/new binding or observation rows at
            # READ COMMITTED. Keep both evidence tables stable until commit;
            # user comments/votes and Teacher aggregate writes are not locked.
            quote = connections[database].ops.quote_name
            tables = ", ".join(quote(model._meta.db_table) for model in
                               (TeacherSourceBinding, TeacherAppointmentEvidence))
            with connections[database].cursor() as cursor:
                cursor.execute(f"LOCK TABLE {tables} IN SHARE MODE")
        ids = sorted(row["teacher_id"] for row in source.decisions)
        queryset = Teacher.objects.using(database).filter(pk__in=ids).order_by("pk")
        queryset = queryset.select_for_update(no_key=True) if connections[database].vendor == "postgresql" else queryset.select_for_update()
        locked_teachers = {str(teacher.pk): teacher for teacher in queryset}
        # Bindings are immutable through this entrance; lock their rows as well
        # so a concurrent administration change cannot invalidate the review.
        list(TeacherSourceBinding.objects.using(database).filter(
            binding_kind="profile", teacher_id__in=ids).order_by("pk").select_for_update().values_list("pk", flat=True))
        list(TeacherAppointmentEvidence.objects.using(database).filter(
            binding__binding_kind="profile", binding__teacher_id__in=ids).order_by("pk").select_for_update().values_list("pk", flat=True))
        current = build_department_plan(source, database=database)
        assert_reviewed_plan(reviewed_plan, current)
        run = begin_run(KIND, current, database)
        for change in current["payload"]["changes"]:
            teacher = locked_teachers[change["teacher_id"]]
            teacher.department = change["after"]["department"]
            teacher.updated_at = timezone.now()
            teacher.save(using=database, update_fields=["department", "updated_at"])
            record_change(run, "teachers.Teacher", str(teacher.pk), change["before"], change["after"], change["evidence"], database)
        finalize_run(run, current["payload"]["counts"], database)
        commit_cache(run, invalidate_teacher_directory, database)
    run.refresh_from_db(using=database)
    return {"mode": "apply", "run_id": str(run.pk), "postprocess_status": run.postprocess_status,
            "postprocess_error": run.postprocess_error, "plan": current}
