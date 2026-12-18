"""Finite reviewed identity/appointment additions, without Teacher writes.

The historical profile run is evidence of its actual writes, not a snapshot of
every profile field. Current values absent from that ledger are retained facts,
never promoted to an approval by the baseline run.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from django.core.exceptions import ValidationError
from django.db import connections

from core.catalog_sync import (
    assert_reviewed_plan, begin_run, catalog_transaction, code_version, content_hash,
    database_identity, ensure_catalog_ready, finalize_run, record_change, seal_plan,
)
from core.models import CatalogSyncChange, CatalogSyncRun
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services.teacher_review import compile_teacher_review
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, digest, load_teacher_source
from teachers.services.teacher_sync import _source_identifier_collisions, _teacher_identifiers
from teachers.services.teacher_sync_contracts import (
    TeacherPlanContractError, require_teacher_plan_contract,
)

KIND = "teacher_identity_supplement"
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
PACKAGE_KEYS = frozenset({"version", "kind", "release", "source", "baseline_review", "review",
                          "baseline_contract", "expected_contexts", "expected_teachers"})
PERSON_IDENTIFIERS = ("email", "orcid", "scopus", "researcherid")


def _json(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise TeacherSyncError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result
    try:
        body = Path(path).read_bytes()
        return body, json.loads(body, object_pairs_hook=pairs)
    except (OSError, ValueError, UnicodeError) as exc:
        raise TeacherSyncError(f"Cannot read fixed identity supplement input ({type(exc).__name__}).") from exc


def _hash(body):
    return hashlib.sha256(body).hexdigest()


def _without_symlinks(path):
    """Check the supplied path before resolution, including its ancestors."""
    path = Path(path).expanduser().absolute()
    if any(part.is_symlink() for part in (*reversed(path.parents), path)):
        raise TeacherSyncError("Fixed supplement inputs cannot use symbolic links.")
    return path


def _relative(root, name):
    if not isinstance(name, str) or not name or Path(name).is_absolute() or ".." in Path(name).parts:
        raise TeacherSyncError("Supplement references require package-relative paths without '..'.")
    path = _without_symlinks(root / name).resolve()
    if not path.is_relative_to(root) or path == root:
        raise TeacherSyncError("Supplement reference escapes its package.")
    return path


def _reference(root, item):
    if not isinstance(item, dict) or set(item) != {"path", "sha256"} or not isinstance(item["sha256"], str) or not SHA256.fullmatch(item["sha256"]):
        raise TeacherSyncError("Supplement reference requires exact path/SHA256.")
    path = _relative(root, item["path"])
    body, data = _json(path)
    if _hash(body) != item["sha256"]:
        raise TeacherSyncError("Supplement reference SHA256 differs.")
    return path, data


@dataclass(frozen=True)
class IdentitySupplementPackage:
    path: Path
    sha256: str
    raw: dict[str, Any]

    def metadata(self):
        return {"package_sha256": self.sha256, "release": self.raw["release"],
                "source": self.raw["source"], "review": self.raw["review"],
                "baseline_review": self.raw["baseline_review"],
                "baseline_contract": self.raw["baseline_contract"]}


def load_identity_supplement_package(path):
    path = _without_symlinks(path).resolve()
    body, raw = _json(path)
    if not isinstance(raw, dict) or set(raw) != PACKAGE_KEYS or type(raw.get("version")) is not int or raw["version"] != 1 or raw["kind"] != KIND:
        raise TeacherSyncError("Identity supplement requires exact version 1 package schema.")
    if not isinstance(raw["release"], str) or not raw["release"].strip():
        raise TeacherSyncError("Supplement release is required.")
    for field in ("expected_contexts", "expected_teachers"):
        if type(raw[field]) is not int or raw[field] <= 0:
            raise TeacherSyncError("Finite supplement requires positive expected context/teacher counts.")
    contract = raw["baseline_contract"]
    if not isinstance(contract, dict) or set(contract) != {"version", "code_versions"} or type(contract["version"]) is not int or contract["version"] != 1:
        raise TeacherSyncError("Unsupported historical teacher baseline contract.")
    versions = contract["code_versions"]
    if not isinstance(versions, list) or not versions or any(not isinstance(v, str) or not SHA256.fullmatch(v) for v in versions) or len(set(versions)) != len(versions):
        raise TeacherSyncError("Historical code versions require distinct SHA256 fingerprints.")
    for ref in ("source", "review", "baseline_review"):
        ref_path, ref_data = _reference(path.parent, raw[ref])
        if ref == "source":
            _source_inventory_paths(ref_path, ref_data)
    return IdentitySupplementPackage(path, _hash(body), raw)


def _source_inventory_paths(path, manifest):
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list):
        raise TeacherSyncError("Fixed original source requires a file inventory.")
    for entry in manifest["files"]:
        if not isinstance(entry, dict):
            raise TeacherSyncError("Original source file inventory is malformed.")
        _relative(path.parent, entry.get("path"))


def _portable_source(path):
    path = _without_symlinks(path).resolve()
    _, manifest = _json(path)
    _source_inventory_paths(path, manifest)
    return load_teacher_source(path)


def _ledger_signature(label, object_id, before, after, evidence):
    # Generated binding/observation UUIDs are not part of the original plan.
    return content_hash({"model": label.lower(), "object": object_id if label.lower() == "teachers.teacher" else None,
                         "before": before, "after": after, "evidence": evidence})


def validate_applied_teacher_run(run_id, compiled_manifest_path, original_source_path, portable_review_path,
                                *, database="default", allowed_code_versions=None):
    """Read an applied v1 profile run and verify its complete archived chain.

Restored rehearsals may have a different endpoint realm, but must retain the
same catalog UUID and the actual run stored in that database. New plans always
bind to the current full database identity.
"""
    ensure_catalog_ready(database)
    try:
        run = CatalogSyncRun.objects.using(database).get(pk=run_id)
    except (CatalogSyncRun.DoesNotExist, ValueError, ValidationError) as exc:
        raise TeacherSyncError("Historical teacher baseline run is absent or invalid.") from exc
    plan = run.plan
    if run.kind != "teachers" or run.status != "applied" or run.completed_at is None or not isinstance(plan, dict) or plan.get("kind") != "teachers" or type(plan.get("version")) is not int or plan["version"] != 1:
        raise TeacherSyncError("Baseline must be a completed applied v1 teacher profile run.")
    if run.postprocess_status not in {"completed", "not_required"}:
        raise TeacherSyncError("Baseline postprocessing is incomplete. Repair it before continuing.")
    if plan.get("fingerprint") != content_hash({k: v for k, v in plan.items() if k != "fingerprint"}):
        raise TeacherSyncError("Historical teacher plan fingerprint differs.")
    try:
        require_teacher_plan_contract(plan, "teachers", current_producer=code_version(),
                                      declared_producers=allowed_code_versions)
    except TeacherPlanContractError as exc:
        raise TeacherSyncError(str(exc)) from exc
    old_identity = plan.get("database_identity")
    current_identity = database_identity(database)
    if not isinstance(old_identity, str) or old_identity.split(":", 1)[0] != current_identity.split(":", 1)[0]:
        raise TeacherSyncError("Historical baseline belongs to another catalog database.")
    manifest_body, manifest = _json(_without_symlinks(compiled_manifest_path))
    review_body, review = _json(_without_symlinks(portable_review_path))
    source = _portable_source(original_source_path)
    if not isinstance(manifest, dict) or not isinstance(review, dict) or _hash(manifest_body) != plan.get("source", {}).get("sha256"):
        raise TeacherSyncError("Baseline compiled manifest does not match its stored run source SHA256.")
    if manifest.get("compiled_for_database_identity") != old_identity or manifest.get("portable_review_sha256") != _hash(review_body) or manifest.get("original_source_manifest_sha256") != source.manifest_sha256 or review.get("source_manifest_sha256") != source.manifest_sha256:
        raise TeacherSyncError("Baseline compiled manifest/review/original-source chain differs.")
    if source.identity_decisions or source.field_decisions or source.compiled_database_identity:
        raise TeacherSyncError("Baseline original source must be portable, not compiled for a target.")
    expected_source = {"namespace": manifest.get("namespace"), "release": manifest.get("release"),
                       "sha256": _hash(manifest_body), "files": list(source.files), "records": len(source.records)}
    if manifest.get("files") != list(source.files) or manifest.get("total_records") != len(source.records) or manifest.get("namespace") != source.namespace or plan.get("source") != expected_source:
        raise TeacherSyncError("Baseline source file inventory differs from the fixed original source.")
    payload = plan.get("payload")
    if not isinstance(payload, dict) or any(not isinstance(payload.get(k), list) for k in ("changes", "bindings", "observations")) or not isinstance(payload.get("identity_state"), dict):
        raise TeacherSyncError("Unsupported historical teacher plan payload.")
    expected, teacher_changes = Counter(), {}
    try:
        for change in payload["changes"]:
            target = change["teacher_id"]
            before, after = change["before"], change["after"]
            if target in teacher_changes or not after or set(before) != set(after) or set(after) - set(PROFILE_FIELDS):
                raise TeacherSyncError("Historical teacher changes violate the profile write contract.")
            teacher_changes[target] = change
            expected[_ledger_signature("teachers.teacher", target, before, after, change["evidence"])] += 1
        for values in payload["bindings"]:
            expected[_ledger_signature("teachers.teachersourcebinding", None, {}, values, values["evidence"])] += 1
        for values in payload["observations"]:
            expected[_ledger_signature("teachers.teacherappointmentevidence", None, {}, values, {"teacher_id": values["teacher_id"]})] += 1
    except (KeyError, TypeError) as exc:
        raise TeacherSyncError("Historical teacher plan contains malformed writes.") from exc
    changes = list(CatalogSyncChange.objects.using(database).filter(run=run).order_by("pk"))
    actual = Counter(_ledger_signature(c.model_label, c.object_id, c.before, c.after, c.evidence) for c in changes)
    if actual != expected or run.counts != payload.get("counts"):
        raise TeacherSyncError("Historical teacher change ledger is incomplete or differs from its applied plan.")
    metadata = {"run_id": str(run.pk), "plan_fingerprint": plan["fingerprint"],
                "historical_code_version": plan["code_version"], "database_identity": old_identity,
                "source_sha256": source.manifest_sha256, "compiled_manifest_sha256": _hash(manifest_body),
                "source_manifest_sha256": _hash(manifest_body), "original_source_manifest_sha256": source.manifest_sha256,
                "portable_review_sha256": _hash(review_body), "postprocess_status": run.postprocess_status,
                "ledger_sha256": content_hash([{ "id": str(c.pk), "model_label": c.model_label, "object_id": c.object_id,
                    "before": c.before, "after": c.after, "evidence": c.evidence,
                    "compensated_fields": c.compensated_fields} for c in changes])}
    return {"metadata": metadata, "run": run, "plan": plan, "teacher_changes": teacher_changes,
            "compiled_manifest": manifest, "portable_review": review, "original_source": source,
            "ledger": changes}


def validate_teacher_baseline(package, baseline_run_id, baseline_manifest, *, database="default"):
    source_path, _ = _reference(package.path.parent, package.raw["source"])
    review_path, _ = _reference(package.path.parent, package.raw["baseline_review"])
    return validate_applied_teacher_run(baseline_run_id, baseline_manifest, source_path, review_path,
                                       database=database, allowed_code_versions=package.raw["baseline_contract"]["code_versions"])


def _review_body_evidence(package, review):
    if not isinstance(review, dict) or not isinstance(review.get("decisions"), list) or not review["decisions"]:
        raise TeacherSyncError("Supplement requires finite reviewed identity decisions.")
    if (type(review.get("version")) is not int or review["version"] != 1
            or any(isinstance(decision, dict) and ("target_binding_refs" in decision or "target_binding_state" in decision)
                   for decision in review["decisions"])):
        raise TeacherSyncError("Finite B5 supplement supports only legacy version 1 reviews without target binding guards.")
    for decision in review["decisions"]:
        if not isinstance(decision, dict) or decision.get("action") != "identity_reuse" or "expected_existing_context" not in decision or any(k in decision for k in ("field", "value", "clear", "before_value")):
            raise TeacherSyncError("Supplement accepts only exact guarded identity_reuse decisions, not profile writes.")
        evidence = decision.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise TeacherSyncError("Supplement requires frozen official body evidence.")
        for item in evidence:
            if not isinstance(item, dict) or not isinstance(item.get("body_sha256"), str) or not SHA256.fullmatch(item["body_sha256"]):
                raise TeacherSyncError("Supplement evidence requires frozen body path/SHA256.")
            path = _relative(package.path.parent, item.get("body_file"))
            try:
                body = path.read_bytes()
            except OSError as exc:
                raise TeacherSyncError("Cannot read frozen official evidence body.") from exc
            excerpt = item.get("excerpt")
            if _hash(body) != item["body_sha256"] or not isinstance(excerpt, str) or not excerpt or excerpt.encode() not in body:
                raise TeacherSyncError("Official excerpt is not present in its frozen body or the body hash differs.")


def build_identity_supplement_plan(package, baseline_run_id, baseline_manifest, *, database="default"):
    current_package = load_identity_supplement_package(package.path)
    if current_package.sha256 != package.sha256:
        raise TeacherSyncError("Supplement package changed after loading.")
    baseline = validate_teacher_baseline(package, baseline_run_id, baseline_manifest, database=database)
    source = baseline["original_source"]
    _, review = _reference(package.path.parent, package.raw["review"])
    _review_body_evidence(package, review)
    identities, fields = compile_teacher_review(source, review, database=database)
    if any("raw_digests" in decision for decision in identities.values()):
        raise TeacherSyncError("Finite supplement only supports single raw contexts; use the reviewed profile synchronization entry.")
    if fields or len(identities) != package.raw["expected_contexts"] or len({d["teacher_id"] for d in identities.values()}) != package.raw["expected_teachers"]:
        raise TeacherSyncError("Supplement finite reviewed context/teacher counts differ.")
    teachers = {str(t.pk): t for t in Teacher.objects.using(database).all().order_by("pk")}
    owners = defaultdict(set)
    for target, teacher in teachers.items():
        for kind, value in _teacher_identifiers(teacher).items():
            if value:
                owners[kind, value].add(target)
    records = {}
    for record in source.records:
        if record.source_key in identities:
            records.setdefault(record.source_key, record)
    collisions = _source_identifier_collisions(source.records)
    bindings, observations, contexts, binding_state, after_binding_state = [], [], [], [], []
    states, profiles, retention = {}, {}, {}
    target_ids = {d["teacher_id"] for d in identities.values()}
    related_binding_state = [{"id": str(binding.pk), "namespace": binding.namespace,
        "relation_key": binding.relation_key, "binding_kind": binding.binding_kind,
        "context_digest": binding.context_digest, "teacher_id": str(binding.teacher_id), "evidence": binding.evidence}
        for binding in TeacherSourceBinding.objects.using(database).filter(teacher_id__in=target_ids, binding_kind="profile").order_by("pk")]
    later = list(CatalogSyncChange.objects.using(database).filter(model_label="teachers.teacher", object_id__in=target_ids,
                 run__created_at__gt=baseline["run"].created_at).order_by("created_at", "pk"))
    last_owners = {(change.object_id, field): str(change.run_id) for change in later for field in change.after}
    baseline_changes = {change.object_id: change for change in baseline["ledger"] if change.model_label == "teachers.teacher"}
    for source_key, decision in sorted(identities.items()):
        record, target = records[source_key], decision["teacher_id"]
        teacher = teachers[target]
        old_ids = _teacher_identifiers(teacher)
        agreed = []
        if any(field in record.conflicts for field in ("orcid_id", "scopus_id", "researcherid_id")):
            raise TeacherSyncError("Supplement source person identifiers conflict.")
        for kind in PERSON_IDENTIFIERS:
            value = record.identifiers.get(kind)
            if not value:
                continue
            if old_ids.get(kind) and old_ids[kind] != value or owners.get((kind, value), set()) - {target}:
                raise TeacherSyncError("Supplement source contradicts an existing person identifier owner.")
            if owners.get((kind, value)) == {target}:
                agreed.append((kind, value))
        if not agreed:
            raise TeacherSyncError("Supplement requires a unique existing email/external person identifier agreement.")
        if not any(value.casefold() in e["excerpt"].casefold() for _, value in agreed for e in decision["evidence"]):
            raise TeacherSyncError("Frozen ownership excerpt does not contain an agreed person identifier.")
        key = {"namespace": source.namespace, "binding_kind": "profile", "relation_key": record.relation_key,
               "context_digest": record.context_digest}
        binding = TeacherSourceBinding.objects.using(database).filter(**key).first()
        if binding and str(binding.teacher_id) != target:
            raise TeacherSyncError("Existing source binding points to a different teacher; never rebind.")
        source_collisions = [dict(c, existing_teacher_ids=sorted(owners.get(k, set()))) for k, c in collisions.items()
                             if record.identifiers.get(k[0]) == k[1]]
        evidence = {"method": "reviewed", "source_key": source_key, "raw_digest": record.raw_digest,
                    "source_name": record.name, "source_department": record.department,
                    "identifiers": record.identifiers, "matched_kinds": sorted(k for k, _ in agreed),
                    "field_presence": record.presence, "review_reason": decision["reason"],
                    "profile_write_policy": "identity_evidence_only", "supplement_package_sha256": package.sha256,
                    "official": decision["evidence"], "reviewed_source_identifier_collisions": source_collisions}
        if not binding:
            bindings.append({**key, "teacher_id": target, "evidence": evidence})
        observation_digest = digest(record.observation)
        exists = binding and TeacherAppointmentEvidence.objects.using(database).filter(binding=binding, observation_digest=observation_digest).exists()
        if exists:
            observed = TeacherAppointmentEvidence.objects.using(database).get(binding=binding, observation_digest=observation_digest)
            if observed.observation != record.observation:
                raise TeacherSyncError("Existing observation digest does not match its immutable body.")
        else:
            observations.append({"relation_key": record.relation_key, "context_digest": record.context_digest,
                                 "source_sha256": source.manifest_sha256, "observation_digest": observation_digest,
                                 "observation": record.observation, "teacher_id": target})
        binding_state.append({**key, "teacher_id": target, "binding_id": str(binding.pk) if binding else None,
                              "observation_exists": bool(exists)})
        after_binding_state.append({**key, "teacher_id": target, "evidence": binding.evidence if binding else evidence,
            "observation_digest": observation_digest, "observation": record.observation,
            "observation_source_sha256": observed.source_sha256 if exists else source.manifest_sha256})
        contexts.append({"file": record.file, "row": record.row, "source_key": source_key, "raw_digest": record.raw_digest,
                         "name": record.name, "department": record.department, "role_category": record.observation.get("role_category", ""),
                         "relation_key": record.relation_key, "context_digest": record.context_digest,
                         "teacher_id": target, "compiled_identity_decision": decision})
        states[target] = {"name": teacher.name, "email": teacher.email, "department": teacher.department, "identifiers": old_ids}
        profiles[target] = {field: getattr(teacher, field) for field in PROFILE_FIELDS}
        written = baseline["teacher_changes"].get(target, {}).get("after", {})
        ledger = baseline_changes.get(target)
        retention[target] = {}
        for field, value in profiles[target].items():
            item = {"current": value, "policy": "retain_target_current", "recorded_by_A": field in written}
            if field not in written:
                item["status"] = "not_recorded_by_A"
            else:
                item["A_after"] = written[field]
                item["status"] = "A_same" if value == written[field] else "A_changed"
                if ledger and field in ledger.compensated_fields:
                    item["status"] = "A_compensated"
            if (target, field) in last_owners:
                item["latest_catalog_run"] = last_owners[target, field]
                item["status"] = "later_catalog_change"
            retention[target][field] = item
    counts = {"source_records": len(source.records), "approved_contexts": len(contexts), "matched_teachers": len(states),
              "bindings_created": len(bindings), "observations_created": len(observations), "teacher_updated": 0,
              "fields_updated": 0, "teacher_created": 0, "teacher_deleted": 0, "teacher_merged": 0,
              "profile_fields_retained": sum(len(fields) for fields in profiles.values()),
              "profile_fields_recorded_by_A": sum(item["recorded_by_A"] for fields in retention.values() for item in fields.values())}
    return seal_plan(KIND, database, package.metadata(), {"baseline": baseline["metadata"], "changes": [],
        "identity_state": states, "profile_state": profiles, "profile_retention": retention,
        "selected_contexts": contexts, "bindings": bindings, "observations": observations,
        "binding_state": binding_state, "expected_after_binding_state": after_binding_state,
        "related_binding_state": related_binding_state, "counts": counts})


def synchronize_identity_supplement(package, baseline_run_id, baseline_manifest, *, database="default", reviewed_plan=None):
    if reviewed_plan is None:
        return {"mode": "dry-run", "plan": build_identity_supplement_plan(package, baseline_run_id, baseline_manifest, database=database)}
    with catalog_transaction(database, protect_teacher_identity=True):
        ids = sorted(reviewed_plan.get("payload", {}).get("identity_state", {}))
        query = Teacher.objects.using(database).filter(pk__in=ids).order_by("pk")
        query = query.select_for_update(no_key=True, nowait=True) if connections[database].vendor == "postgresql" else query.select_for_update()
        list(query)
        bindings = TeacherSourceBinding.objects.using(database).filter(teacher_id__in=ids).order_by("pk")
        bindings = bindings.select_for_update(no_key=True, nowait=True) if connections[database].vendor == "postgresql" else bindings.select_for_update()
        list(bindings)
        current = build_identity_supplement_plan(package, baseline_run_id, baseline_manifest, database=database)
        assert_reviewed_plan(reviewed_plan, current)
        run = begin_run(KIND, current, database)
        for values in current["payload"]["bindings"]:
            binding = TeacherSourceBinding.objects.using(database).create(**values)
            record_change(run, "teachers.TeacherSourceBinding", str(binding.pk), {}, values, values["evidence"], database)
        namespace = current["payload"]["expected_after_binding_state"][0]["namespace"]
        for values in current["payload"]["observations"]:
            binding = TeacherSourceBinding.objects.using(database).get(namespace=namespace, binding_kind="profile",
                       relation_key=values["relation_key"], context_digest=values["context_digest"])
            observation = TeacherAppointmentEvidence.objects.using(database).create(binding=binding, source_sha256=values["source_sha256"],
                          observation_digest=values["observation_digest"], observation=values["observation"])
            record_change(run, "teachers.TeacherAppointmentEvidence", str(observation.pk), {}, values, {"teacher_id": values["teacher_id"]}, database)
        finalize_run(run, current["payload"]["counts"], database, postprocess_status="not_required")
    return {"mode": "apply", "run_id": str(run.pk), "postprocess_status": "not_required", "plan": current}
