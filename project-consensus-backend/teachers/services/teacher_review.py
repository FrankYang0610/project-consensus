"""Resolve reviewed portable identity evidence into a private target-bound source.

This operation reads the target database and writes a new input directory. It
never fetches evidence, approves candidates, or changes business records.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

from core.catalog_sync import database_identity, ensure_catalog_ready
from teachers.models import Teacher, TeacherSourceBinding
from teachers.services.teacher_department_evidence import (
    DepartmentEvidenceError, collect_body_evidence_inputs, collect_receipt_evidence_inputs,
    evidence_body_reference, safe_package_file,
)
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, canonical_url, load_teacher_source, teacher_review_features
from teachers.services.teacher_identity import name_tokens, teacher_identifiers
from teachers.services.teacher_legacy_seed import load_historical_seed_files, resolve_legacy_seed, validate_legacy_holds
from teachers.services.teacher_legacy_course import load_historical_course_files, course_attachment_inputs, resolve_legacy_course

IDENTIFIERS = frozenset({"email", "profile_url", "orcid", "scopus", "researcherid"})
CONTEXT_FIELDS = frozenset({"name", "email", "department"})


def _review_value_equal(actual, expected):
    """Compare reviewed JSON values without bool/int or nested coercion."""
    if type(actual) is not type(expected):
        return False
    if isinstance(actual, list):
        return len(actual) == len(expected) and all(_review_value_equal(a, b) for a, b in zip(actual, expected, strict=True))
    if isinstance(actual, dict):
        return actual.keys() == expected.keys() and all(_review_value_equal(actual[key], expected[key]) for key in actual)
    return actual == expected


def _context_variant_members(records):
    """Validate reviewed variants, without inferring that equal names are identities."""
    names = {name_tokens(record.name) for record in records}
    if len(names) != 1 or not next(iter(names), ()):
        raise TeacherSyncError("Reviewed source context variants have different name tokens.")
    for kind in ("email", "orcid", "scopus", "researcherid"):
        # Invalid published mailboxes are still nonempty conflicting evidence;
        # excluding them from automatic identifiers must not turn them into
        # missing values that another raw occurrence can silently override.
        values = ({record.email.casefold() for record in records if record.email}
                  if kind == "email" else
                  {record.identifiers.get(kind) for record in records if record.identifiers.get(kind)})
        if len(values) > 1 or any(f"{kind}_id" in record.conflicts for record in records):
            raise TeacherSyncError(f"Reviewed source context variants have contradicting {kind} identifiers.")
    return sorted(({"file": record.file, "row": record.row, "raw_digest": record.raw_digest}
                   for record in records), key=lambda value: (value["file"], value["row"], value["raw_digest"]))


def _context(value):
    if not isinstance(value, dict) or set(value) != CONTEXT_FIELDS or any(not isinstance(v, str) for v in value.values()):
        raise TeacherSyncError("Legacy target context requires exact name, email and department.")
    return {field: value[field] for field in sorted(CONTEXT_FIELDS)}


def _context_key(value):
    return tuple(value[field] for field in sorted(CONTEXT_FIELDS))


BINDING_REF_FIELDS = frozenset({"namespace", "relation_key", "binding_kind", "context_digest"})


def _binding_ref_key(ref):
    if (not isinstance(ref, dict) or set(ref) != BINDING_REF_FIELDS
            or any(not isinstance(value, str) or not value.strip() or value != value.strip() for value in ref.values())
            or len(ref["namespace"]) > 64 or len(ref["relation_key"]) > 2048
            or ref["binding_kind"] != "profile" or re.fullmatch(r"[0-9a-f]{64}", ref["context_digest"]) is None):
        raise TeacherSyncError("Target binding references require the complete normalized profile binding natural key.")
    return tuple(ref[field] for field in sorted(BINDING_REF_FIELDS))


def _review_binding_states(bindings, required_keys):
    states = defaultdict(list)
    for binding in bindings:
        ref = {field: getattr(binding, field) for field in BINDING_REF_FIELDS}
        key = tuple(ref[field] for field in sorted(BINDING_REF_FIELDS))
        if key not in required_keys:
            continue
        states[_binding_ref_key(ref)].append({**ref, "binding_id": str(binding.pk),
            "teacher_id": str(binding.teacher_id), "evidence": binding.evidence,
            "created_at": binding.created_at.isoformat(), "updated_at": binding.updated_at.isoformat()})
    return states


def _target_binding_keys(decision):
    refs = decision.get("target_binding_refs")
    if refs is None and "target_binding_refs" not in decision:
        return []
    if not isinstance(refs, list) or not refs:
        raise TeacherSyncError("Target binding references must be an explicit nonempty list.")
    keys = [_binding_ref_key(ref) for ref in refs]
    if len(keys) != len(set(keys)):
        raise TeacherSyncError("Duplicate target binding reference.")
    return keys


def _resolve_target(decision, owners, contexts, binding_states=None):
    target = decision.get("target_identifiers")
    if not isinstance(target, dict) or not target or set(target) - IDENTIFIERS:
        raise TeacherSyncError("Target selectors require supported strong identifiers.")
    known = {}
    for kind, value in target.items():
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise TeacherSyncError("Target identifiers must be nonempty normalized strings.")
        if ids := owners.get((kind, value), set()):
            known[kind] = ids
    binding_keys = _target_binding_keys(decision)
    bound_target = None
    if binding_keys:
        if "expected_existing_context" not in decision:
            raise TeacherSyncError("A target binding requires the complete existing name, email and department context.")
        bound_owners = set()
        for key in binding_keys:
            rows = (binding_states or {}).get(key, [])
            if len(rows) != 1:
                raise TeacherSyncError("Target binding reference is absent or not unique.")
            bound_owners.add(rows[0]["teacher_id"])
        if len(bound_owners) != 1:
            raise TeacherSyncError("Target binding references disagree on one existing teacher.")
        actual_state = [binding_states[key][0] for key in binding_keys]
        if "target_binding_state" in decision and not _review_value_equal(decision["target_binding_state"], actual_state):
            raise TeacherSyncError("Compiled target binding state changed; prepare and review this source again.")
        bound_target = next(iter(bound_owners))
        if any(ids != {bound_target} for ids in known.values()):
            raise TeacherSyncError("Target binding contradicts an existing strong identifier owner or shared owners.")
    duplicate_kinds = {kind for kind, ids in known.items() if len(ids) > 1}
    if duplicate_kinds and "expected_existing_context" not in decision:
        raise TeacherSyncError(f"Portable target has duplicate {sorted(duplicate_kinds)[0]} owners.")
    if not binding_keys and not duplicate_kinds and "expected_existing_context" not in decision and "identifier_owner_contexts" not in decision:
        candidate_ids = set().union(*known.values()) if known else set()
        if len(candidate_ids) != 1:
            raise TeacherSyncError("Portable identifiers do not agree on one existing target; investigate on this database.")
        return next(iter(candidate_ids)), target

    # An explicit legacy context can distinguish preserved rows, but cannot
    # substitute for a strong identifier or disregard any contradictory owner.
    expected = _context(decision.get("expected_existing_context"))
    candidates = {teacher_id for teacher_id, value in contexts.items() if value == expected}
    if len(candidates) != 1 or not (known or binding_keys):
        raise TeacherSyncError("Legacy context does not identify exactly one strongly identified existing target.")
    teacher_id = next(iter(candidates))
    if binding_keys and bound_target != teacher_id:
        raise TeacherSyncError("Target binding owner contradicts the complete existing context.")
    if any(teacher_id not in ids for ids in known.values()):
        raise TeacherSyncError("Legacy context contradicts an existing strong identifier owner.")
    declared = decision.get("identifier_owner_contexts", {})
    if not isinstance(declared, dict) or set(declared) != duplicate_kinds:
        raise TeacherSyncError("Portable target has duplicate identifier owners; review every complete owner context.")
    for kind in duplicate_kinds:
        values = declared[kind]
        if not isinstance(values, list):
            raise TeacherSyncError("Duplicate identifier owner contexts must be a complete list.")
        actual = sorted(_context_key(contexts[owner]) for owner in known[kind])
        reviewed = sorted(_context_key(_context(value)) for value in values)
        if actual != reviewed:
            raise TeacherSyncError(f"Reviewed duplicate {kind} owner contexts differ on this target.")
    return teacher_id, target


def _evidence(items):
    if not isinstance(items, list) or not items:
        raise TeacherSyncError("Every portable decision requires official evidence.")
    for item in items:
        if not isinstance(item, dict):
            raise TeacherSyncError("Official evidence must be an object.")
        url, excerpt, observed = item.get("source_url"), item.get("excerpt"), item.get("observed_at")
        try:
            URLValidator(schemes=["https", "http"])(url)
        except (ValidationError, TypeError) as error:
            raise TeacherSyncError("Evidence requires an absolute official URL.") from error
        parts = urlsplit(url)
        host = (parts.hostname or "").casefold()
        polyu = host == "polyu.edu.hk" or host.endswith(".polyu.edu.hk")
        registry = item.get("source_kind") == "orcid_registry" and (
            host == "pub.orcid.org" and re.fullmatch(r"/v3\.0/\d{4}-\d{4}-\d{4}-\d{3}[\dX]/person/?", parts.path)
            or host == "orcid.org" and re.fullmatch(r"/\d{4}-\d{4}-\d{4}-\d{3}[\dX]/?", parts.path)
        )
        if parts.username is not None or parts.password is not None or not (polyu or registry):
            raise TeacherSyncError("Evidence must use an official PolyU host or explicit ORCID person registry without credentials.")
        try:
            timestamp = datetime.fromisoformat(observed) if isinstance(observed, str) else None
        except ValueError as error:
            raise TeacherSyncError("Evidence has an invalid timestamp.") from error
        if timestamp is None or timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise TeacherSyncError("Evidence needs a timezone-aware acquisition time.")
        if not isinstance(excerpt, str) or not excerpt.strip() or item.get("excerpt_sha256") != hashlib.sha256(excerpt.encode()).hexdigest():
            raise TeacherSyncError("Evidence excerpt is absent or its checksum differs.")
        # Hashes preserve reviewed input integrity; they do not prove its truth.
        if item.get("reviewer_kind") not in {"agent_investigated", "user_confirmed"}:
            raise TeacherSyncError("A portable override requires an explicit evidence review, not a fuzzy candidate.")
        try:
            evidence_body_reference(item)
        except DepartmentEvidenceError as error:
            raise TeacherSyncError(str(error)) from error


def compile_teacher_review(source, review, *, database="default", historical_seed_records=None, historical_course_records=None):
    """Return decisions for this target without modifying it."""
    ensure_catalog_ready(database)
    if not isinstance(review, dict) or type(review.get("version")) is not int or review["version"] not in {1, 2, 3, 4}:
        raise TeacherSyncError("Portable teacher review version must be integer 1, 2, 3 or 4.")
    if review.get("source_manifest_sha256") != source.manifest_sha256 or not isinstance(review.get("decisions"), list):
        raise TeacherSyncError("Portable review must match the exact source manifest and contain decisions.")
    if source.identity_decisions or source.field_decisions or source.compiled_database_identity:
        raise TeacherSyncError("Compile from the portable original source, not a previous target's decisions.")
    has_legacy = any(isinstance(d, dict) and "target_legacy_seed" in d for d in review["decisions"])
    if has_legacy and (review["version"] not in {3, 4} or not historical_seed_records or not review.get("historical_seed_files")):
        raise TeacherSyncError("Historical seed locators require portable v3 and verified historical attachments.")
    if not has_legacy and (review.get("historical_seed_files") or historical_seed_records):
        raise TeacherSyncError("Historical seed attachments require explicit historical decisions.")
    has_course = any(isinstance(d, dict) and "target_legacy_course" in d for d in review["decisions"])
    if has_course and (review["version"] != 4 or not historical_course_records or not review.get("historical_course_files")):
        raise TeacherSyncError("Historical course locators require portable v4 and verified provenance attachments.")
    if not has_course and (review.get("historical_course_files") or historical_course_records):
        raise TeacherSyncError("Historical course attachments require explicit historical decisions.")
    records = {(r.file, r.row): r for r in source.records}
    source_keys = defaultdict(set)
    context_records = defaultdict(list)
    for record in source.records:
        source_keys[record.source_key].add(record.raw_digest)
        context_records[record.source_key].append(record)
    owners, contexts = defaultdict(set), {}
    teachers = {str(t.pk): t for t in Teacher.objects.using(database).all().order_by("id")}
    for teacher in teachers.values():
        contexts[str(teacher.pk)] = {field: getattr(teacher, field) for field in sorted(CONTEXT_FIELDS)}
        for kind, value in teacher_identifiers(teacher).items():
            if value:
                owners[kind, value].add(str(teacher.pk))
    has_binding_refs = any(isinstance(decision, dict) and "target_binding_refs" in decision for decision in review["decisions"])
    if has_binding_refs and review["version"] not in {2, 3, 4}:
        raise TeacherSyncError("Explicit target binding references require portable teacher review version 2.")
    required_binding_keys = {key for decision in review["decisions"] if isinstance(decision, dict)
                             for key in _target_binding_keys(decision)}
    binding_states = _review_binding_states(TeacherSourceBinding.objects.using(database).filter(
        namespace=source.namespace, binding_kind="profile"), required_binding_keys) if has_binding_refs else {}
    legacy_bindings = list(TeacherSourceBinding.objects.using(database).filter(namespace=source.namespace, binding_kind="profile")) if has_legacy or has_course else []
    legacy_cache = {}
    identities, fields, handled = {}, {}, set()
    for decision in review["decisions"]:
        if not isinstance(decision, dict) or decision.get("action") not in {"identity_reuse", "field_choice", "field_hold"}:
            raise TeacherSyncError("Portable action must be identity_reuse, field_choice or field_hold.")
        if any(key in decision for key in ("target_binding_state", "legacy_seed_state", "legacy_source_selectors", "legacy_course_state", "legacy_course_source_selectors")):
            raise TeacherSyncError("Portable decisions cannot contain database-bound state.")
        reason = decision.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise TeacherSyncError("Portable decisions require a concrete reason.")
        _evidence(decision.get("evidence"))
        selectors = decision.get("source_selectors")
        if not isinstance(selectors, list) or not selectors:
            raise TeacherSyncError("Portable decisions require exact source selectors.")
        selected = []
        for selector in selectors:
            if not isinstance(selector, dict) or type(selector.get("row")) is not int:
                raise TeacherSyncError("Source selectors require file and integer row.")
            record = records.get((selector.get("file"), selector["row"]))
            if record is None or selector.get("source_key") != record.source_key or selector.get("raw_digest") != record.raw_digest:
                raise TeacherSyncError("Portable source selector is stale or absent.")
            if selector.get("name") != record.name or selector.get("department") != record.department:
                raise TeacherSyncError("Portable source identity context differs.")
            selected.append(record)
        binding_keys = _target_binding_keys(decision)
        selected_bindings = {tuple({"namespace": source.namespace, "relation_key": record.relation_key,
            "binding_kind": "profile", "context_digest": record.context_digest}[field] for field in sorted(BINDING_REF_FIELDS))
            for record in selected}
        if not set(binding_keys).issubset(selected_bindings):
            raise TeacherSyncError("Target binding references must belong to the exact selected source contexts.")
        target_guard = {key: decision[key] for key in ("expected_existing_context", "identifier_owner_contexts", "target_binding_refs") if key in decision}
        if "target_legacy_course" in decision:
            teacher_id, state = resolve_legacy_course(decision, records=historical_course_records, teachers=teachers,
                source_records=source.records, owners=owners, bindings=legacy_bindings, cache=legacy_cache)
            target_guard.update(target_legacy_course=decision["target_legacy_course"], legacy_course_state=state,
                                legacy_course_source_selectors=selectors)
            target_selector = {}
        elif "target_legacy_seed" in decision:
            teacher_id, state = resolve_legacy_seed(decision, records=historical_seed_records, teachers=teachers,
                source_records=source.records, owners=owners, bindings=legacy_bindings, cache=legacy_cache)
            target_guard.update(target_legacy_seed=decision["target_legacy_seed"], legacy_seed_state=state, legacy_source_selectors=selectors)
            target_selector = {}
        else:
            teacher_id, target = _resolve_target(decision, owners, contexts, binding_states)
            target_selector = {"target_identifiers": target}
        if binding_keys:
            target_guard["target_binding_state"] = [binding_states[key][0] for key in binding_keys]
        if decision["action"] == "identity_reuse":
            allow_variants = decision.get("allow_context_variants", False)
            if type(allow_variants) is not bool:
                raise TeacherSyncError("allow_context_variants must be an explicit boolean.")
            occurrences = [(record.file, record.row, record.raw_digest) for record in selected]
            if len(occurrences) != len(set(occurrences)):
                raise TeacherSyncError("Duplicate portable identity source selector.")
            selected_contexts = defaultdict(list)
            for record in selected:
                selected_contexts[record.source_key].append(record)
            for source_key, selected_rows in selected_contexts.items():
                record = selected_rows[0]
                # Existing source decisions are keyed by context; raw selectors
                # cannot be silently collapsed when that key has multiple rows.
                raw_guard = {"raw_digest": record.raw_digest}
                if len(source_keys[source_key]) != 1:
                    if not allow_variants:
                        raise TeacherSyncError("Reviewed source context has multiple raw records; correct its identity attribution first.")
                    members = _context_variant_members(context_records[source_key])
                    selected_members = _context_variant_members(selected_rows)
                    if selected_members != members:
                        raise TeacherSyncError("Reviewed source context variants require complete source selector coverage.")
                    raw_guard = {"raw_digests": sorted(source_keys[source_key]), "context_selectors": members}
                if source_key in identities:
                    raise TeacherSyncError("Duplicate portable identity decision.")
                identities[source_key] = {**raw_guard, "teacher_id": teacher_id, "reason": reason,
                                          "evidence": decision["evidence"], **target_selector, **target_guard}
        else:
            field = decision.get("field")
            hold = decision["action"] == "field_hold"
            if field not in PROFILE_FIELDS or ("before_value" not in decision if hold else "value" not in decision):
                raise TeacherSyncError("Field choice requires one permitted profile field and an explicit value.")
            key = (teacher_id, field)
            if key in handled:
                raise TeacherSyncError("Duplicate portable field choice.")
            handled.add(key)
            actual = [{"file": r.file, "row": r.row, "raw_digest": r.raw_digest,
                       "values": r.conflicts.get(field, [r.fields[field]] if field in r.fields else [])} for r in selected]
            if not _review_value_equal(decision.get("observed_candidates"), actual):
                raise TeacherSyncError("Field choice does not cover the exact source candidates.")
            if not hold and decision.get("clear") is not True and not any(
                _review_value_equal(decision["value"], candidate)
                for row in actual for candidate in row["values"]
            ):
                raise TeacherSyncError("Field choice must select a value from its reviewed source rows.")
            current = getattr(teachers[teacher_id], field)
            retained = {}
            if hold:
                if "clear" in decision or "value" in decision:
                    raise TeacherSyncError("A field hold cannot clear or substitute a value.")
                if not _review_value_equal(current, decision["before_value"]):
                    raise TeacherSyncError("The retained field changed since review; investigate its new value.")
                retained = {"retain": True, "before_value": current}
            clear_guard = {}
            if "clear" in decision and type(decision["clear"]) is not bool:
                raise TeacherSyncError("An explicit clear flag must be boolean.")
            if decision.get("clear") is True:
                value = decision["value"]
                if value not in ("", [], None) or "before_value" not in decision:
                    raise TeacherSyncError("Explicit clearing requires an empty after value and the reviewed before value.")
                if not any(_review_value_equal(current, reviewed) for reviewed in (decision["before_value"], value)):
                    raise TeacherSyncError("The field no longer has its reviewed before value; investigate before clearing.")
                clear_guard = {"clear": True, "before_value": decision["before_value"]}
            if not hold and decision.get("clear") is not True and "before_value" in decision:
                if not any(_review_value_equal(current, reviewed) for reviewed in (decision["before_value"], decision["value"])):
                    raise TeacherSyncError("The field no longer has its reviewed before or approved after value.")
                clear_guard = {"before_value": decision["before_value"]}
            if binding_keys and field == "profile_url" and not hold and isinstance(decision["value"], str):
                other_owners = owners.get(("profile_url", canonical_url(decision["value"])), set()) - {teacher_id}
                if other_owners:
                    raise TeacherSyncError("The reviewed profile URL belongs to another existing teacher.")
            fields.setdefault(teacher_id, {})[field] = {"value": decision["before_value"] if hold else decision["value"], "reason": reason,
                "source_keys": sorted({r.source_key for r in selected}), "evidence": decision["evidence"], **target_selector,
                **target_guard, **clear_guard, **retained}
    validate_legacy_holds(identities, fields)
    validate_legacy_holds(identities, fields, locator_key="target_legacy_course")
    return identities, fields


def prepare_reviewed_teacher_source(source_path, review_path, output, *, database="default"):
    """Create a new private immutable source; original files/index are untouched."""
    source_path, review_path, output = (Path(p).expanduser().absolute() for p in (source_path, review_path, output))
    if output.exists() or output.is_symlink():
        raise TeacherSyncError("Reviewed source destination already exists.")
    try:
        source_path = safe_package_file(source_path.parent, source_path.name)
        review_path = safe_package_file(review_path.parent, review_path.name)
    except DepartmentEvidenceError as error:
        raise TeacherSyncError(str(error)) from error
    source = load_teacher_source(source_path)
    try:
        review_bytes = review_path.read_bytes()
        review = json.loads(review_bytes)
    except (OSError, ValueError) as error:
        raise TeacherSyncError("Cannot read portable teacher review.") from error
    if not isinstance(review, dict):
        raise TeacherSyncError("Portable teacher review requires an object.")
    historical_files, historical_records = load_historical_seed_files(
        review.get("historical_seed_files", []), review_path.parent,
        reserved_paths=("manifest.json", *(entry["path"] for entry in source.files)),
    )
    course_files, course_records = load_historical_course_files(review.get("historical_course_files", []), review_path.parent,
        reserved_paths=("manifest.json", *(entry["path"] for entry in source.files), *(entry["path"] for entry in historical_files)))
    course_inputs = course_attachment_inputs(course_files)
    try:
        body_inputs, evidence_counts = collect_body_evidence_inputs(
            review.get("decisions"), review_path.parent,
            reserved_paths=("manifest.json", *(entry["path"] for entry in source.files), *(entry["path"] for entry in historical_files), *course_inputs),
        )
        receipt_inputs, receipt_counts = collect_receipt_evidence_inputs(
            review.get("decisions"), review_path.parent, body_inputs=body_inputs,
            reserved_paths=("manifest.json", *(entry["path"] for entry in source.files), *(entry["path"] for entry in historical_files), *course_inputs),
        )
    except DepartmentEvidenceError as error:
        raise TeacherSyncError(str(error)) from error
    identities, fields = compile_teacher_review(source, review, database=database, historical_seed_records=historical_records, historical_course_records=course_records)
    original_bytes = source_path.read_bytes()
    if hashlib.sha256(original_bytes).hexdigest() != source.manifest_sha256:
        raise TeacherSyncError("Source manifest changed while preparing its reviewed copy.")
    original = json.loads(original_bytes)
    original.update(release=source.release + "-target-reviewed", identity_decisions=identities, field_decisions=fields,
        compiled_for_database_identity=database_identity(database), portable_review_sha256=hashlib.sha256(review_bytes).hexdigest(),
        original_source_manifest_sha256=source.manifest_sha256,
        evidence_body_files=[{"path": name, "sha256": expected} for name, (_, expected) in sorted(body_inputs.items())],
        evidence_receipt_files=[{"path": name, "sha256": expected} for name, (_, expected) in sorted(receipt_inputs.items())])
    if historical_files:
        original["historical_seed_files"] = list(historical_files)
    if course_files:
        original["historical_course_files"] = list(course_files)
    features = teacher_review_features(identities, fields)
    if features:
        original.update(version=2, required_features=sorted(features))
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".teacher-review-", dir=output.parent))
    try:
        temporary.chmod(0o700)
        for entry in source.files:
            source_file = source_path.parent / entry["path"]
            content = source_file.read_bytes()
            if hashlib.sha256(content).hexdigest() != entry["sha256"]:
                raise TeacherSyncError("Source changed while preparing its reviewed copy.")
            target = temporary / entry["path"]
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            target.write_bytes(content)
            target.chmod(0o600)
        historical_inputs = {entry["path"]: (review_path.parent / entry["path"], entry["sha256"]) for entry in historical_files}
        historical_inputs.update({name: (review_path.parent / name, checksum) for name, checksum in course_inputs.items()})
        for name, (source_file, expected) in {**body_inputs, **receipt_inputs, **historical_inputs}.items():
            kind = "historical seed" if name in historical_inputs else "body" if name in body_inputs else "receipt"
            try:
                source_file = safe_package_file(review_path.parent, name)
                content = source_file.read_bytes()
            except (DepartmentEvidenceError, OSError) as error:
                raise TeacherSyncError(f"Evidence {kind} changed while preparing its reviewed copy.") from error
            if hashlib.sha256(content).hexdigest() != expected:
                raise TeacherSyncError(f"Evidence {kind} changed while preparing its reviewed copy.")
            target = temporary / name
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            target.write_bytes(content)
            target.chmod(0o600)
        if review_path.read_bytes() != review_bytes:
            raise TeacherSyncError("Portable review changed while preparing its reviewed copy.")
        manifest = temporary / "manifest.json"
        # The manifest's byte hash seals the plan. Binding references can be
        # assembled from sets in different orders across worker processes.
        manifest.write_text(json.dumps(original, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        manifest.chmod(0o600)
        # Run the same strict source/type validation before publishing the copy.
        load_teacher_source(manifest)
        os.rename(temporary, output)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return {"manifest": str(output / "manifest.json"), "manifest_sha256": hashlib.sha256((output / "manifest.json").read_bytes()).hexdigest(),
            "source_records": len(source.records), "identity_decisions": len(identities),
            "field_decisions": sum(len(v) for v in fields.values()), "database_written": False,
            "target_bound": True, "evidence_validation": evidence_counts,
            "receipt_evidence_validation": receipt_counts}
