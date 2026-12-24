"""Compile fixed department decisions against already adopted source bindings.

The portable review has no target UUIDs. Compilation writes a new private input
package, never business rows, and does not approve unadopted source contexts.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import tempfile

from core.catalog_sync import database_identity, ensure_catalog_ready
from django.db import connections, transaction
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services.teacher_departments import (
    DepartmentSyncError, build_department_plan, department_adoption_state, load_department_source,
)
from teachers.services.teacher_review import _evidence
from teachers.services.teacher_source import TeacherSyncError, digest, load_teacher_source
from teachers.services.teacher_department_evidence import DepartmentEvidenceError


REVIEW_KEYS = frozenset({"version", "release", "source_commit", "source_manifest_sha256", "authority_files", "decisions"})
DECISION_KEYS = frozenset({"decision_id", "source_selectors", "binding_refs", "expected_name", "expected_email",
                           "before_department", "selected_department", "candidate_departments", "reason", "evidence"})
SELECTOR_KEYS = frozenset({"file", "row", "source_key", "raw_digest", "name", "department"})
REF_KEYS = frozenset({"namespace", "relation_key", "context_digest"})


def _text(value, label, *, nonempty=False):
    if not isinstance(value, str) or (nonempty and (not value.strip() or value != value.strip())):
        raise DepartmentSyncError(f"{label} requires a normalized string")
    return value


def _hash(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def _safe_file(root, relative):
    _text(relative, "package path", nonempty=True)
    path = PurePosixPath(relative)
    if path.is_absolute() or not path.parts or any(part in {".", ".."} for part in relative.split("/")) or "\\" in relative:
        raise DepartmentSyncError("Package paths must be relative without traversal")
    candidate = root
    for part in path.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise DepartmentSyncError("Package files and directories cannot be symbolic links")
    if not candidate.is_file() or not candidate.resolve().is_relative_to(root):
        raise DepartmentSyncError("Package authority file is absent or outside its package")
    return candidate


def compile_department_review(source, review, *, database="default"):
    """Resolve a consistent, complete adopted evidence set without writing rows."""
    ensure_catalog_ready(database)
    with transaction.atomic(using=database):
        if connections[database].vendor == "postgresql":
            quote = connections[database].ops.quote_name
            tables = ", ".join(quote(model._meta.db_table) for model in
                               (TeacherSourceBinding, TeacherAppointmentEvidence))
            with connections[database].cursor() as cursor:
                cursor.execute(f"LOCK TABLE {tables} IN SHARE MODE")
        return _compile_department_review(source, review, database=database)


def _compile_department_review(source, review, *, database):
    if source.compiled_database_identity or source.identity_decisions or source.field_decisions:
        raise DepartmentSyncError("Compile departments from the original portable teacher source")
    if not isinstance(review, dict) or set(review) != REVIEW_KEYS or type(review.get("version")) is not int or review["version"] != 1:
        raise DepartmentSyncError("Portable department review requires exact version 1 schema")
    if review["source_manifest_sha256"] != source.manifest_sha256:
        raise DepartmentSyncError("Portable department review has a stale source manifest")
    for field in ("release", "source_commit"):
        _text(review[field], field, nonempty=True)
    if not isinstance(review["decisions"], list) or not review["decisions"]:
        raise DepartmentSyncError("Portable department review requires decisions")
    records = {(r.file, r.row): r for r in source.records}
    bindings = {(b.namespace, b.relation_key, b.context_digest): b for b in
                TeacherSourceBinding.objects.using(database).filter(namespace=source.namespace, binding_kind="profile")}
    observations = set(TeacherAppointmentEvidence.objects.using(database).filter(binding_id__in=[b.pk for b in bindings.values()])
                       .values_list("binding_id", "observation_digest"))
    adopted_records = {}
    for record in source.records:
        binding = bindings.get((source.namespace, record.relation_key, record.context_digest))
        if binding is not None and (binding.pk, digest(record.observation)) in observations:
            adopted_records.setdefault(str(binding.teacher_id), set()).add((record.file, record.row))
    teachers = {str(t.pk): t for t in Teacher.objects.using(database).all()}
    decisions, identifiers, consumed = {}, set(), set()
    for row in review["decisions"]:
        if not isinstance(row, dict) or set(row) != DECISION_KEYS:
            raise DepartmentSyncError("Portable department decision contains missing or unknown fields")
        decision_id = _text(row["decision_id"], "decision_id", nonempty=True)
        if decision_id in identifiers:
            raise DepartmentSyncError("Duplicate portable department decision")
        identifiers.add(decision_id)
        for field in ("expected_name", "expected_email", "before_department"):
            _text(row[field], field)
        _text(row["reason"], "reason", nonempty=True)
        _text(row["selected_department"], "selected_department", nonempty=True)
        if not isinstance(row["evidence"], dict) or not row["evidence"]:
            raise DepartmentSyncError("Portable department decision requires reviewed evidence")
        if "official" in row["evidence"]:
            _evidence(row["evidence"]["official"])
        selectors = row["source_selectors"]
        if not isinstance(selectors, list) or not selectors:
            raise DepartmentSyncError("Portable department decision requires exact source selectors")
        refs, target_ids, selected_records = set(), set(), set()
        for selector in selectors:
            if not isinstance(selector, dict) or set(selector) != SELECTOR_KEYS or type(selector["row"]) is not int:
                raise DepartmentSyncError("Source selector requires exact file, integer row and identity context")
            for field in SELECTOR_KEYS - {"row"}:
                _text(selector[field], f"selector.{field}")
            record = records.get((selector["file"], selector["row"]))
            if record is None or any(selector[field] != getattr(record, field) for field in SELECTOR_KEYS):
                raise DepartmentSyncError("Portable source selector is stale or absent")
            if (record.file, record.row) in consumed:
                raise DepartmentSyncError("Source selector is repeated across department decisions")
            consumed.add((record.file, record.row))
            selected_records.add((record.file, record.row))
            ref = (source.namespace, record.relation_key, record.context_digest)
            binding = bindings.get(ref)
            if binding is None:
                raise DepartmentSyncError("Source binding is absent; adopt this context through the reviewed identity workflow first")
            if (binding.pk, digest(record.observation)) not in observations:
                raise DepartmentSyncError("Exact source observation has not been adopted")
            refs.add(ref)
            target_ids.add(str(binding.teacher_id))
        declared = row["binding_refs"]
        if not isinstance(declared, list) or not declared:
            raise DepartmentSyncError("Binding references are required")
        normalized_refs = set()
        for ref in declared:
            if not isinstance(ref, dict) or set(ref) != REF_KEYS:
                raise DepartmentSyncError("Binding reference has an invalid schema")
            key = tuple(_text(ref[field], field, nonempty=True) for field in ("namespace", "relation_key", "context_digest"))
            if key in normalized_refs:
                raise DepartmentSyncError("Duplicate binding reference")
            normalized_refs.add(key)
        if normalized_refs != refs or len(target_ids) != 1:
            raise DepartmentSyncError("All exact binding references must resolve to one existing teacher")
        target_id = next(iter(target_ids))
        if selected_records != adopted_records.get(target_id, set()):
            raise DepartmentSyncError("Department decision must cover every adopted physical source record for this teacher")
        teacher = teachers[target_id]
        if (teacher.name, teacher.email) != (row["expected_name"], row["expected_email"]):
            raise DepartmentSyncError("Teacher name/email drift during department compilation")
        if teacher.department not in (row["before_department"], row["selected_department"]):
            raise DepartmentSyncError("Teacher department drift during department compilation")
        if target_id in decisions:
            raise DepartmentSyncError("Multiple portable decisions target one teacher; review a single combined decision")
        decisions[target_id] = {field: row[field] for field in DECISION_KEYS - {"decision_id", "source_selectors"}}
        decisions[target_id]["teacher_id"] = target_id
    return {"version": 3, "release": review["release"], "source_commit": review["source_commit"],
            "compiled_for_database_identity": database_identity(database),
            "adoption_state": department_adoption_state(decisions, database=database),
            "portable_review_sha256": "",
            "authority_files": [], "decisions": [decisions[key] for key in sorted(decisions)]}


def prepare_reviewed_teacher_departments(source_path, review_path, output, *, database="default"):
    source_path, review_path, output = map(lambda p: Path(p).expanduser(), (source_path, review_path, output))
    if source_path.is_symlink() or review_path.is_symlink():
        raise DepartmentSyncError("Source and review manifests cannot be symbolic links")
    if output.exists() or output.is_symlink():
        raise DepartmentSyncError("Department output already exists; preserve it")
    source_path, review_path, output = source_path.resolve(), review_path.resolve(), output.resolve()
    try:
        source_bytes, review_bytes = source_path.read_bytes(), review_path.read_bytes()
        original, review = json.loads(source_bytes), json.loads(review_bytes)
        if not isinstance(original, dict) or not isinstance(original.get("files"), list):
            raise DepartmentSyncError("Teacher source requires a manifest object with files")
        # Validate every path before loading source content.
        for entry in original.get("files", []):
            _safe_file(source_path.parent, entry["path"])
        source = load_teacher_source(source_path)
        compiled = compile_department_review(source, review, database=database)
        from teachers.services.teacher_department_evidence import (
            collect_department_evidence_inputs,
        )
        inputs = {"source/manifest.json": (source_path, hashlib.sha256(source_bytes).hexdigest()),
                  "review.json": (review_path, hashlib.sha256(review_bytes).hexdigest())}
        for entry in source.files:
            relative = "source/" + entry["path"]
            if relative in inputs:
                raise DepartmentSyncError("Duplicate source inventory path")
            inputs[relative] = (_safe_file(source_path.parent, entry["path"]), entry["sha256"])
        inputs.update(collect_department_evidence_inputs(review_path, reserved_paths=("source", "review.json", "validation.json", "reviewed-departments.json", "compilation.json")))
        compiled["portable_review_sha256"] = hashlib.sha256(review_bytes).hexdigest()
        for path, expected in inputs.values():
            if _hash(path) != expected:
                raise DepartmentSyncError("Fixed package input hash differs")
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=".department-review-", dir=output.parent))
        try:
            temporary.chmod(0o700)
            for relative, (path, expected) in inputs.items():
                target = temporary / relative
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                shutil.copyfile(path, target)
                target.chmod(0o600)
                if _hash(target) != expected or _hash(path) != expected:
                    raise DepartmentSyncError("Package input changed during compilation")
            compiled["authority_files"] = [{"path": name, "sha256": expected}
                                            for name, (_, expected) in sorted(inputs.items())]
            validation = temporary / "validation.json"
            validation.write_text(json.dumps(compiled, ensure_ascii=False), encoding="utf-8")
            counts = build_department_plan(load_department_source(validation), database=database)["payload"]["counts"]
            validation.unlink()
            compiled["authority_files"] = [{"path": name, "sha256": expected}
                                            for name, (_, expected) in sorted(inputs.items())]
            manifest = temporary / "reviewed-departments.json"
            # Freeze object-key order without reordering the approved lists.
            manifest.write_text(json.dumps(compiled, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            manifest.chmod(0o600)
            report = {"version": 1, "database_written": False, "target_bound": True,
                      "database_identity": compiled["compiled_for_database_identity"], "counts": counts,
                      "source_manifest_sha256": source.manifest_sha256,
                      "portable_review_sha256": hashlib.sha256(review_bytes).hexdigest(),
                      "compiled_manifest_sha256": _hash(manifest)}
            receipt = temporary / "compilation.json"
            receipt.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            receipt.chmod(0o600)
            if output.exists() or output.is_symlink():
                raise DepartmentSyncError("Department output appeared during compilation")
            os.rename(temporary, output)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
        return {**report, "manifest": str(output / "reviewed-departments.json")}
    except (OSError, ValueError, TypeError, KeyError, TeacherSyncError, DepartmentEvidenceError) as exc:
        if isinstance(exc, DepartmentSyncError):
            raise
        raise DepartmentSyncError(f"Cannot compile fixed department review ({type(exc).__name__}): {exc}") from exc
