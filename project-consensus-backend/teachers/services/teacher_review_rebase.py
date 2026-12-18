"""Carry approved identity-only and department updates into a new profile input.

Historical runs and reviews are never rewritten. This command reads the target
database and atomically publishes a separate private, target-bound input pack.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from core.catalog_sync import code_version, content_hash, database_identity, ensure_catalog_ready
from core.models import CatalogSyncChange, CatalogSyncRun
from django.core.exceptions import ValidationError
from django.db import connections, transaction
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services.teacher_department_evidence import (
    DepartmentEvidenceError, collect_body_evidence_inputs, collect_receipt_evidence_inputs, safe_package_file,
)
from teachers.services.teacher_review import CONTEXT_FIELDS, _resolve_target, prepare_reviewed_teacher_source
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, digest, load_teacher_source
from teachers.services.teacher_sync import _teacher_identifiers, build_teacher_plan
from teachers.services.teacher_sync_contracts import TeacherPlanContractError, require_teacher_plan_contract


def _read_json(path, label):
    try:
        data = Path(path).read_bytes()
        value = json.loads(data)
    except (OSError, ValueError, UnicodeError) as exc:
        raise TeacherSyncError(f"Cannot read {label} ({type(exc).__name__}).") from exc
    if not isinstance(value, dict):
        raise TeacherSyncError(f"{label} requires a JSON object.")
    return value, hashlib.sha256(data).hexdigest()


def _validated_run(run_id, kind, database):
    try:
        run = CatalogSyncRun.objects.using(database).get(pk=run_id)
    except (CatalogSyncRun.DoesNotExist, ValueError, ValidationError) as exc:
        raise TeacherSyncError(f"Missing applied {kind} run.") from exc
    plan = run.plan
    if run.kind != kind or run.status != "applied" or run.completed_at is None or not isinstance(plan, dict) or plan.get("kind") != kind:
        raise TeacherSyncError(f"The {kind} run is not an applied run of the expected kind.")
    if run.postprocess_status not in {"completed", "not_required"}:
        raise TeacherSyncError(f"The {kind} run committed but postprocessing is incomplete.")
    try:
        require_teacher_plan_contract(plan, kind, current_producer=code_version())
    except TeacherPlanContractError as exc:
        raise TeacherSyncError(str(exc)) from exc
    if plan.get("fingerprint") != content_hash({k: v for k, v in plan.items() if k != "fingerprint"}):
        raise TeacherSyncError(f"The {kind} plan fingerprint is invalid.")
    if plan.get("database_identity") != database_identity(database):
        raise TeacherSyncError(f"The {kind} run belongs to another target database.")
    payload = plan.get("payload")
    if not isinstance(payload, dict) or run.counts != payload.get("counts"):
        raise TeacherSyncError(f"The {kind} run counts do not match its sealed plan.")
    ledger = list(run.changes.using(database).order_by("pk"))
    if any(change.compensated_fields for change in ledger):
        raise TeacherSyncError(f"The {kind} run was compensated; do not rebase it.")
    return run, ledger


def _ledger_digest(ledger):
    return content_hash(sorted([
        {"model_label": c.model_label, "object_id": c.object_id, "before": c.before,
         "after": c.after, "evidence": c.evidence, "compensated_fields": c.compensated_fields}
        for c in ledger
    ], key=lambda item: (item["model_label"], item["object_id"])))


def _validate_department_run(run, ledger, database):
    payload = run.plan["payload"]
    planned = payload.get("changes")
    states = payload.get("identity_state")
    if not isinstance(planned, list) or not isinstance(states, dict):
        raise TeacherSyncError("Department run lacks exact planned changes and target states.")
    by_id = {}
    for row in planned:
        if (not isinstance(row, dict) or set(row.get("before", {})) != {"department"}
                or set(row.get("after", {})) != {"department"} or row.get("teacher_id") in by_id):
            raise TeacherSyncError("Department plan must contain distinct department-only changes.")
        by_id[row["teacher_id"]] = row
    if len(ledger) != len(by_id):
        raise TeacherSyncError("Department ledger does not cover its complete plan.")
    seen = set()
    for change in ledger:
        planned_row = by_id.get(change.object_id)
        if (change.model_label != "teachers.teacher" or planned_row is None
                or change.object_id in seen or change.before != planned_row["before"]
                or change.after != planned_row["after"] or change.evidence != planned_row["evidence"]):
            raise TeacherSyncError("Department ledger differs from its sealed plan.")
        seen.add(change.object_id)
    if len(by_id) != payload["counts"].get("teacher_updated"):
        raise TeacherSyncError("Department change count differs from its sealed plan.")
    teachers = {str(t.pk): t for t in Teacher.objects.using(database).filter(pk__in=states)}
    if set(teachers) != set(states) or not set(by_id).issubset(states):
        raise TeacherSyncError("Department target rows are absent or incomplete.")
    try:
        contract = require_teacher_plan_contract(run.plan, "teacher_departments", current_producer=code_version())
    except TeacherPlanContractError as exc:
        raise TeacherSyncError(str(exc)) from exc
    if contract.requires_adoption_state:
        from teachers.services.teacher_departments import (
            DepartmentSyncError, _validate_adoption_state, department_adoption_state,
        )
        try:
            _validate_adoption_state(payload["adoption_state"], set(states))
        except DepartmentSyncError as exc:
            raise TeacherSyncError(f"Historical department adoption state is invalid: {exc}") from exc
        if department_adoption_state(states, database=database) != payload["adoption_state"]:
            raise TeacherSyncError("Department related-binding/observation adoption state changed after the supported applied run.")
    transitions = {}
    for teacher_id, state in states.items():
        teacher = teachers[teacher_id]
        if (teacher.name, teacher.email) != (state.get("name"), state.get("email")):
            raise TeacherSyncError("Department target name/email drifted after application.")
        row = by_id.get(teacher_id)
        expected_department = row["after"]["department"] if row else state.get("department")
        if teacher.department != expected_department or (row and row["before"]["department"] != state.get("department")):
            raise TeacherSyncError("Department target differs from the recorded before/after values.")
        refs = state.get("binding_refs")
        if not isinstance(refs, list) or not refs:
            raise TeacherSyncError("Department target is missing its reviewed binding guards.")
        for ref in refs:
            if not TeacherSourceBinding.objects.using(database).filter(
                    teacher_id=teacher_id, binding_kind="profile", namespace=ref.get("namespace"),
                    relation_key=ref.get("relation_key"), context_digest=ref.get("context_digest")).exists():
                raise TeacherSyncError("Department source binding is missing or changed.")
        if row:
            old = {"name": teacher.name, "email": teacher.email, "department": row["before"]["department"]}
            key = tuple(old[field] for field in sorted(CONTEXT_FIELDS))
            if key in transitions:
                raise TeacherSyncError("Two department targets share the same complete old context.")
            transitions[key] = {"teacher_id": teacher_id, "before": old,
                                "after": {**old, "department": teacher.department}}
    return by_id, transitions


def _rewrite_guard_contexts(decision, transitions, index):
    changes = []
    contexts = []
    if "expected_existing_context" in decision:
        contexts.append(("expected_existing_context", decision["expected_existing_context"]))
    for kind, values in decision.get("identifier_owner_contexts", {}).items():
        contexts.extend((f"identifier_owner_contexts.{kind}.{number}", value) for number, value in enumerate(values))
    for path, context in contexts:
        if not isinstance(context, dict) or set(context) != CONTEXT_FIELDS:
            raise TeacherSyncError("Review contains an incomplete target context.")
        key = tuple(context[field] for field in sorted(CONTEXT_FIELDS))
        if key in transitions:
            change = transitions[key]
            context["department"] = change["after"]["department"]
            changes.append({"decision_index": index, "guard_path": path, **deepcopy(change)})
    return changes


def _current_owners(database):
    owners, contexts = defaultdict(set), {}
    for teacher in Teacher.objects.using(database).all():
        teacher_id = str(teacher.pk)
        contexts[teacher_id] = {field: getattr(teacher, field) for field in CONTEXT_FIELDS}
        for kind, value in _teacher_identifiers(teacher).items():
            if value:
                owners[kind, value].add(teacher_id)
    return owners, contexts


def _check_profile_state(payload, department_changes, database):
    profiles, states = payload.get("profile_state"), payload.get("identity_state")
    if (not isinstance(profiles, dict) or not profiles or not isinstance(states, dict)
            or set(profiles) != set(states)):
        raise TeacherSyncError("Identity supplement does not seal a complete target profile state.")
    teachers = {str(t.pk): t for t in Teacher.objects.using(database).filter(pk__in=profiles)}
    if set(teachers) != set(profiles):
        raise TeacherSyncError("Identity supplement target is missing.")
    for teacher_id, values in profiles.items():
        teacher = teachers[teacher_id]
        if not isinstance(values, dict) or set(values) != set(PROFILE_FIELDS):
            raise TeacherSyncError("Identity supplement must seal all 22 profile fields.")
        if any(getattr(teacher, field) != value for field, value in values.items()):
            raise TeacherSyncError("Supplement profile retention drifted after B; no automatic restore is allowed.")
        state = states[teacher_id]
        if (teacher.name, teacher.email) != (state.get("name"), state.get("email")):
            raise TeacherSyncError("Supplement name/email identity drifted after B.")
        row = department_changes.get(teacher_id)
        if row and row["before"]["department"] != state.get("department"):
            raise TeacherSyncError("C does not begin at the exact department sealed by B.")
        expected_department = row["after"]["department"] if row else state.get("department")
        if teacher.department != expected_department or state.get("identifiers") != _teacher_identifiers(teacher):
            raise TeacherSyncError("Supplement identity drift is not the recorded C department change.")
    return profiles


def _binding_key(values):
    return tuple(values[key] for key in ("namespace", "binding_kind", "relation_key", "context_digest"))


def validate_applied_identity_supplement(run_id, *, database="default", department_changes=None):
    """Check B before+ledger against exact current bindings and observations."""
    run, ledger = _validated_run(run_id, "teacher_identity_supplement", database)
    payload = run.plan["payload"]
    _check_profile_state(payload, department_changes or {}, database)
    if payload.get("changes") != []:
        raise TeacherSyncError("B contains forbidden Teacher writes.")
    for key in ("bindings", "observations", "binding_state", "expected_after_binding_state", "related_binding_state"):
        if not isinstance(payload.get(key), list):
            raise TeacherSyncError(f"B does not seal its complete {key} state.")
    expected = Counter()
    for values in payload["bindings"]:
        expected[content_hash({"model": "teachers.teachersourcebinding", "before": {},
                               "after": values, "evidence": values["evidence"]})] += 1
    for values in payload["observations"]:
        expected[content_hash({"model": "teachers.teacherappointmentevidence", "before": {},
                               "after": values, "evidence": {"teacher_id": values["teacher_id"]}})] += 1
    actual = Counter(content_hash({"model": change.model_label, "before": change.before,
                                   "after": change.after, "evidence": change.evidence}) for change in ledger)
    if actual != expected:
        raise TeacherSyncError("B ledger differs from its exact permitted binding/observation writes.")
    if (payload["counts"].get("bindings_created") != len(payload["bindings"])
            or payload["counts"].get("observations_created") != len(payload["observations"])):
        raise TeacherSyncError("B binding/observation counts differ from its plan.")
    before_by_key = {_binding_key(values): values for values in payload["binding_state"]}
    after_by_key = {_binding_key(values): values for values in payload["expected_after_binding_state"]}
    if (len(before_by_key) != len(payload["binding_state"]) or len(after_by_key) != len(payload["expected_after_binding_state"])
            or set(before_by_key) != set(after_by_key)):
        raise TeacherSyncError("B seals duplicate or incomplete source contexts.")
    created_bindings = {_binding_key(values): values for values in payload["bindings"]}
    created_observations = {(values["relation_key"], values["context_digest"], values["observation_digest"]): values
                            for values in payload["observations"]}
    planned_binding_ids = {}
    planned_observation_ids = {}
    for change in ledger:
        if change.model_label == "teachers.teachersourcebinding":
            planned_binding_ids[_binding_key(change.after)] = change.object_id
        elif change.model_label == "teachers.teacherappointmentevidence":
            values = change.after
            planned_observation_ids[values["relation_key"], values["context_digest"], values["observation_digest"]] = change.object_id
    for key, values in after_by_key.items():
        before = before_by_key[key]
        lookup = dict(zip(("namespace", "binding_kind", "relation_key", "context_digest"), key, strict=True))
        binding = TeacherSourceBinding.objects.using(database).filter(**lookup).first()
        if binding is None or str(binding.teacher_id) != values["teacher_id"] or binding.evidence != values["evidence"]:
            raise TeacherSyncError("B binding after-state is missing, rebound or edited.")
        expected_id = before["binding_id"] or planned_binding_ids.get(key)
        if str(binding.pk) != expected_id or ((key in created_bindings) != (before["binding_id"] is None)):
            raise TeacherSyncError("B binding UUID does not match before-state plus ledger.")
        observation = TeacherAppointmentEvidence.objects.using(database).filter(binding=binding, observation_digest=values["observation_digest"]).first()
        if (observation is None or observation.observation != values["observation"]
                or digest(observation.observation) != values["observation_digest"]
                or observation.source_sha256 != values["observation_source_sha256"]):
            raise TeacherSyncError("B immutable observation after-state drifted.")
        observation_key = (values["relation_key"], values["context_digest"], values["observation_digest"])
        if ((observation_key in created_observations) == before["observation_exists"]
                or observation_key in created_observations and str(observation.pk) != planned_observation_ids.get(observation_key)):
            raise TeacherSyncError("B observation differs from before-state plus ledger.")
    # Verify all related profile bindings, not only the five newly adopted keys.
    related = {item["id"]: item for item in payload["related_binding_state"]}
    if len(related) != len(payload["related_binding_state"]):
        raise TeacherSyncError("B related-binding snapshot has duplicate UUIDs.")
    for change in ledger:
        if change.model_label == "teachers.teachersourcebinding":
            if change.object_id in related:
                raise TeacherSyncError("B creation ledger collides with an existing binding UUID.")
            related[change.object_id] = {"id": change.object_id, **change.after}
    current = {str(binding.pk): {"id": str(binding.pk), "namespace": binding.namespace,
               "binding_kind": binding.binding_kind, "relation_key": binding.relation_key,
               "context_digest": binding.context_digest, "teacher_id": str(binding.teacher_id), "evidence": binding.evidence}
               for binding in TeacherSourceBinding.objects.using(database).filter(
                   teacher_id__in=payload["profile_state"], binding_kind="profile")}
    if current != related:
        raise TeacherSyncError("B complete related-binding snapshot differs after application.")
    return {"run": run, "ledger": ledger, "plan": run.plan}


def _supplement_decisions(payload, source, transitions, database):
    selected = payload.get("selected_contexts")
    if not isinstance(selected, list) or not selected:
        raise TeacherSyncError("Supplement run has no reviewed source contexts.")
    records = {(r.file, r.row): r for r in source.records}
    owners, contexts = _current_owners(database)
    decisions, selected_by_teacher, seen = [], defaultdict(list), set()
    for row in selected:
        selector = row.get("source_selector") or row.get("source_selectors")
        if isinstance(selector, list):
            if len(selector) != 1:
                raise TeacherSyncError("Supplement context must seal its one exact selector.")
            selector = selector[0]
        if not isinstance(selector, dict):
            selector = {key: row.get(key) for key in ("file", "row", "source_key", "raw_digest", "name", "department")}
        record = records.get((selector.get("file"), selector.get("row")))
        if record is None or any(selector.get(key) != getattr(record, key) for key in ("file", "row", "source_key", "raw_digest", "name", "department")):
            raise TeacherSyncError("Supplement selector does not match the original frozen source.")
        if row.get("relation_key") != record.relation_key or row.get("context_digest") != record.context_digest:
            raise TeacherSyncError("Supplement selector and its applied binding context differ.")
        after_states = {(_binding_key(value)): value for value in payload["expected_after_binding_state"]}
        applied = after_states.get((source.namespace, "profile", record.relation_key, record.context_digest))
        if (applied is None or applied["teacher_id"] != row.get("teacher_id")
                or applied["observation"] != record.observation
                or applied["observation_digest"] != digest(record.observation)):
            raise TeacherSyncError("Supplement selector is not the exact observation applied by B.")
        if record.source_key in seen:
            raise TeacherSyncError("Supplement repeats a source context.")
        seen.add(record.source_key)
        compiled = row.get("compiled_identity_decision")
        if isinstance(compiled, dict) and ("target_binding_refs" in compiled or "target_binding_state" in compiled):
            raise TeacherSyncError("Historical B5 rebase cannot drop binding guards from a compiled supplement.")
        if not isinstance(compiled, dict) or compiled.get("teacher_id") != row.get("teacher_id") or compiled.get("raw_digest") != record.raw_digest:
            raise TeacherSyncError("Supplement context lacks its applied compiled identity decision.")
        decision = {key: deepcopy(compiled[key]) for key in ("target_identifiers", "expected_existing_context", "identifier_owner_contexts", "reason", "evidence") if key in compiled}
        decision.update(action="identity_reuse", source_selectors=[selector])
        _rewrite_guard_contexts(decision, transitions, len(decisions))
        target_id, _ = _resolve_target(decision, owners, contexts)
        if target_id != row["teacher_id"]:
            raise TeacherSyncError("Supplement selectors resolve to a different current teacher.")
        decisions.append(decision)
        selected_by_teacher[target_id].append((record, decision))
    if set(selected_by_teacher) != set(payload["profile_state"]):
        raise TeacherSyncError("Supplement selected contexts and sealed teacher profiles differ.")
    return decisions, selected_by_teacher


def _require_legacy_supplement_review(review):
    """The historical B5 rewriter does not support new compiled-review guards."""
    decisions = review.get("decisions", [])
    if (type(review.get("version")) is not int or review["version"] != 1 or not isinstance(decisions, list)
            or any(isinstance(decision, dict) and (
                "target_binding_refs" in decision or "target_binding_state" in decision)
                for decision in decisions)):
        raise TeacherSyncError("Historical B5 rebase supports only legacy version 1 review semantics; use the ordinary synchronization path.")


def rebase_teacher_review(source_path, review_path, baseline_manifest, identity_supplement_run,
                         department_run, output_dir, *, database="default"):
    """Verify A→B→C and publish a new profile input; never mutate the target."""
    # Import lazily: the supplement owns the authoritative historical A verifier.
    from teachers.services.teacher_identity_supplement import _without_symlinks, validate_applied_teacher_run

    ensure_catalog_ready(database)
    for fixed_path in (source_path, review_path, baseline_manifest):
        _without_symlinks(fixed_path)
    source_path, review_path, baseline_manifest, output = [Path(p).expanduser().resolve() for p in
                                                          (source_path, review_path, baseline_manifest, output_dir)]
    if output.exists():
        raise TeacherSyncError("Rebased source destination already exists.")
    source = load_teacher_source(source_path)
    if source.identity_decisions or source.field_decisions or source.compiled_database_identity:
        raise TeacherSyncError("Rebase requires the original source, not a compiled A manifest.")
    original, review_sha = _read_json(review_path, "original portable teacher review")
    _require_legacy_supplement_review(original)
    if original.get("source_manifest_sha256") != source.manifest_sha256:
        raise TeacherSyncError("Original review is not bound to the frozen source.")
    b_run, b_ledger = _validated_run(identity_supplement_run, "teacher_identity_supplement", database)
    c_run, c_ledger = _validated_run(department_run, "teacher_departments", database)
    if c_run.created_at < b_run.completed_at:
        raise TeacherSyncError("Department C must follow the selected applied identity supplement B.")
    department_changes, transitions = _validate_department_run(c_run, c_ledger, database)
    payload = b_run.plan["payload"]
    baseline_id = payload.get("baseline", {}).get("run_id")
    if not baseline_id:
        raise TeacherSyncError("Supplement run does not identify its original A run.")
    baseline = validate_applied_teacher_run(baseline_id, baseline_manifest, source_path, review_path, database=database)
    if baseline["metadata"] != payload["baseline"]:
        raise TeacherSyncError("The original A audit chain changed after B was sealed.")
    if b_run.created_at < baseline["run"].completed_at:
        raise TeacherSyncError("Identity supplement B must follow the original applied profile run A.")
    validate_applied_identity_supplement(identity_supplement_run, database=database, department_changes=department_changes)
    profiles = _check_profile_state(payload, department_changes, database)
    if payload.get("changes") != []:
        raise TeacherSyncError("Identity supplement contains forbidden teacher profile changes.")
    supplemental, selected_by_teacher = _supplement_decisions(payload, source, transitions, database)
    rebased = deepcopy(original)
    guard_changes = []
    for index, decision in enumerate(rebased["decisions"]):
        guard_changes.extend(_rewrite_guard_contexts(decision, transitions, index))
    owners, contexts = _current_owners(database)
    preserved, replaced = [], []
    for index, decision in enumerate(rebased["decisions"]):
        if decision.get("action") in {"field_choice", "field_hold"}:
            teacher_id, _ = _resolve_target(decision, owners, contexts)
            if teacher_id in profiles:
                replaced.append({"decision_index": index, "teacher_id": teacher_id,
                                 "field": decision.get("field"), "old_decision_sha256": content_hash(decision)})
                continue
        if decision.get("action") == "identity_reuse":
            selected_keys = {item.get("source_key") for item in decision.get("source_selectors", [])}
            if selected_keys & {row["source_key"] for row in payload["selected_contexts"]}:
                raise TeacherSyncError("Original review already contains a supplemented identity selector.")
        preserved.append(decision)
    holds = []
    retention = payload.get("profile_retention", {})
    for teacher_id, rows in sorted(selected_by_teacher.items()):
        base = rows[0][1]
        selectors = [deepcopy(row[1]["source_selectors"][0]) for row in rows]
        for field in PROFILE_FIELDS:
            decision = {key: deepcopy(base[key]) for key in ("target_identifiers", "expected_existing_context", "identifier_owner_contexts", "evidence") if key in base}
            decision.update(action="field_hold", field=field, before_value=profiles[teacher_id][field],
                            source_selectors=deepcopy(selectors),
                            observed_candidates=[{"file": record.file, "row": record.row, "raw_digest": record.raw_digest,
                                                  "values": record.conflicts.get(field, [record.fields[field]] if field in record.fields else [])}
                                                 for record, _ in rows],
                            reason="Retain the actual complete profile sealed by identity-only B; this is not an assertion that A approved fields absent from its ledger.")
            holds.append(decision)
    rebased["decisions"] = [*preserved, *supplemental, *holds]
    chain = {"original_review_sha256": review_sha, "original_source_manifest_sha256": source.manifest_sha256,
             "baseline_manifest_sha256": hashlib.sha256(baseline_manifest.read_bytes()).hexdigest(),
             "baseline_run_id": str(baseline_id), "baseline_validation": baseline["metadata"],
             "identity_supplement_run_id": str(b_run.pk), "identity_supplement_fingerprint": b_run.plan["fingerprint"],
             "identity_supplement_ledger_sha256": _ledger_digest(b_ledger),
             "department_run_id": str(c_run.pk), "department_fingerprint": c_run.plan["fingerprint"],
             "department_ledger_sha256": _ledger_digest(c_ledger), "database_identity": database_identity(database)}
    # A validator can return a raw plan as supporting data; the report contains
    # provenance only, never substitutes a modified historical run.
    chain["baseline_validation"] = {key: value for key, value in chain["baseline_validation"].items()
                                      if key not in {"plan", "teacher_changes"}}
    rebased["rebase_chain"] = chain
    def validate_current(compiled):
        validate_applied_identity_supplement(identity_supplement_run, database=database, department_changes=department_changes)
        final_c_run, final_c_ledger = _validated_run(department_run, "teacher_departments", database)
        if final_c_run.plan != c_run.plan or _ledger_digest(final_c_ledger) != _ledger_digest(c_ledger):
            raise TeacherSyncError("Department audit chain changed during compilation.")
        _validate_department_run(final_c_run, final_c_ledger, database)
        final_baseline = validate_applied_teacher_run(baseline_id, baseline_manifest, source_path, review_path, database=database)
        if final_baseline["metadata"] != payload["baseline"]:
            raise TeacherSyncError("The original A audit chain changed during compilation.")
        fresh = build_teacher_plan(load_teacher_source(compiled["manifest"]), database=database)
        _require_zero_profile_writes(fresh)
        return {"zero_write_plan_fingerprint": fresh["fingerprint"], "counts": fresh["payload"]["counts"]}

    report = {"version": 1, "audit_chain": chain, "guard_transitions": guard_changes,
              "replaced_profile_decisions": replaced, "supplemented_identity_decisions": len(supplemental),
              "retained_profile_decisions": len(holds), "profile_retention_basis": retention,
              "postprocess_status": {"identity_supplement": b_run.postprocess_status,
                                     "departments": c_run.postprocess_status}}
    return _publish_rebased_review(source_path, review_path, source, review_sha, rebased, output,
                                   report, validate_current, database=database)


def _publish_rebased_review(source_path, review_path, source, review_sha, rebased, output,
                            report, validate_current, *, database):
    """Copy reviewed evidence and publish one new package after caller validation."""
    reserved = ("portable-review.json", "compiled-source", "rebase-report.json")
    try:
        body_inputs, evidence_counts = collect_body_evidence_inputs(rebased["decisions"], review_path.parent, reserved_paths=reserved)
        receipt_inputs, receipt_counts = collect_receipt_evidence_inputs(
            rebased["decisions"], review_path.parent, body_inputs=body_inputs, reserved_paths=reserved,
        )
    except DepartmentEvidenceError as error:
        raise TeacherSyncError(f"Cannot collect rebased evidence from original review package: {error}") from error
    body_inventory = [{"path": name, "sha256": expected} for name, (_, expected) in sorted(body_inputs.items())]
    receipt_inventory = [{"path": name, "sha256": expected} for name, (_, expected) in sorted(receipt_inputs.items())]
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".teacher-review-rebase-", dir=output.parent))
    try:
        temporary.chmod(0o700)
        new_review = temporary / "portable-review.json"
        new_review.write_text(json.dumps(rebased, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        new_review.chmod(0o600)
        for name, (_, expected) in {**body_inputs, **receipt_inputs}.items():
            try:
                original_file = safe_package_file(review_path.parent, name)
                content = original_file.read_bytes()
                if hashlib.sha256(content).hexdigest() != expected:
                    raise TeacherSyncError(f"Rebased evidence changed before copying: {name}")
                target = temporary / name
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with target.open("xb") as stream:
                    stream.write(content)
                target.chmod(0o600)
            except (DepartmentEvidenceError, OSError) as error:
                raise TeacherSyncError(f"Cannot preserve rebased evidence: {name}") from error
        compiled = prepare_reviewed_teacher_source(source_path, new_review, temporary / "compiled-source", database=database)
        if _read_json(review_path, "original review")[1] != review_sha:
            raise TeacherSyncError("Original review changed during compilation.")
        if load_teacher_source(source_path).metadata() != source.metadata():
            raise TeacherSyncError("Original frozen source changed during compilation.")
        report.update(validate_current(compiled))
        try:
            final_bodies, _ = collect_body_evidence_inputs(
                rebased["decisions"], review_path.parent, reserved_paths=reserved, inventory=body_inventory,
            )
            collect_receipt_evidence_inputs(rebased["decisions"], review_path.parent,
                body_inputs=final_bodies, reserved_paths=reserved, inventory=receipt_inventory)
        except DepartmentEvidenceError as error:
            raise TeacherSyncError(f"Rebased evidence changed during compilation: {error}") from error
        report.update(original_review_preserved=True, database_written=False,
                      new_review_sha256=hashlib.sha256(new_review.read_bytes()).hexdigest(),
                      manifest_sha256=compiled["manifest_sha256"], evidence_body_files=body_inventory,
                      evidence_receipt_files=receipt_inventory, evidence_validation=evidence_counts,
                      receipt_evidence_validation=receipt_counts)
        (temporary / "rebase-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        (temporary / "rebase-report.json").chmod(0o600)
        os.rename(temporary, output)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    result = {"manifest": str(output / "compiled-source/manifest.json"),
            "review": str(output / "portable-review.json"), "report": str(output / "rebase-report.json"),
            "manifest_sha256": report["manifest_sha256"], "target_bound": True, "database_written": False,
            "guard_transitions": len(report["guard_transitions"]),
            "supplemented_identity_decisions": report.get("supplemented_identity_decisions", 0),
            "retained_profile_decisions": report.get("retained_profile_decisions", 0)}
    if "mode" in report:
        result["mode"] = report["mode"]
    return result


@contextmanager
def _readonly_rebase_snapshot(database):
    """Keep all provenance and owner reads in one snapshot without business writes."""
    connection = connections[database]
    if connection.in_atomic_block:
        raise TeacherSyncError("Department rebase requires a fresh read-only transaction.")
    with transaction.atomic(using=database):
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        yield


def _require_zero_profile_writes(plan):
    payload = plan["payload"]
    if any(payload.get(key) != [] for key in ("changes", "bindings", "observations")):
        raise TeacherSyncError("Department rebase requires a zero-write profile plan.")
    for key in ("teacher_updated", "fields_updated", "bindings_created", "observations_created",
                "teacher_created", "teacher_deleted", "teacher_merged"):
        if type(payload.get("counts", {}).get(key)) is not int or payload["counts"][key] != 0:
            raise TeacherSyncError("Department rebase requires exact zero profile write counts.")


def _validate_department_continuation(baseline, run_id, source_path, original_source, *, database):
    """Validate actual C input and ledger, never infer a transition from current values."""
    from teachers.services.teacher_departments import DepartmentSyncError, load_department_source

    run, ledger = _validated_run(run_id, "teacher_departments", database)
    if run.plan["code_version"] != code_version():
        raise TeacherSyncError("Department-only rebase requires baseline and C from this installed producer.")
    if run.created_at < baseline["run"].completed_at:
        raise TeacherSyncError("Department C must follow the selected zero-write profile baseline.")
    try:
        source = load_department_source(source_path)
    except DepartmentSyncError as exc:
        raise TeacherSyncError(f"Cannot validate applied department input: {exc}") from exc
    if source.source_version != 3 or source.metadata() != run.plan["source"]:
        raise TeacherSyncError("Department C input differs from its exact applied v3 source.")
    try:
        archived_source = safe_package_file(source.path.parent, "source/manifest.json")
        if hashlib.sha256(archived_source.read_bytes()).hexdigest() != original_source.manifest_sha256:
            raise TeacherSyncError("Department C input is not derived from the original frozen teacher source.")
        if load_teacher_source(archived_source).metadata() != original_source.metadata():
            raise TeacherSyncError("Department C source inventory differs from the original frozen source.")
    except (DepartmentEvidenceError, OSError) as exc:
        raise TeacherSyncError(f"Cannot validate archived department source ({type(exc).__name__}).") from exc
    changes, transitions = _validate_department_run(run, ledger, database)
    if not changes:
        raise TeacherSyncError("Use the actual changed department C run, not its zero-write repeat.")
    states = run.plan["payload"]["identity_state"]
    old_states = baseline["plan"]["payload"]["identity_state"]
    if set(states) != {row["teacher_id"] for row in source.decisions} or not set(states).issubset(old_states):
        raise TeacherSyncError("Department targets do not match the baseline and the applied input.")
    for row in source.decisions:
        teacher_id, state = row["teacher_id"], states[row["teacher_id"]]
        if any(state.get(field) != old_states[teacher_id].get(field) for field in CONTEXT_FIELDS):
            raise TeacherSyncError("Department C did not begin at the exact baseline identity context.")
        if (state["name"], state["email"], state["binding_refs"]) != (
                row["expected_name"], row["expected_email"], row["binding_refs"]):
            raise TeacherSyncError("Department C identity guards differ from its applied input.")
        change = changes.get(teacher_id)
        if change:
            if (state["department"] != row["before_department"]
                    or change["after"]["department"] != row["selected_department"]):
                raise TeacherSyncError("Department C transition differs from its reviewed input.")
            expected_evidence = {"candidate_departments": row["candidate_departments"],
                                 "reason": row["reason"], "binding_refs": row["binding_refs"],
                                 "official": row["evidence"], "source_manifest_sha256": source.manifest_sha256}
            if change["evidence"] != expected_evidence:
                raise TeacherSyncError("Department C evidence differs from its frozen reviewed source.")
        elif state["department"] != row["selected_department"]:
            raise TeacherSyncError("Department C omitted a reviewed department change.")
    expected_counts = {"source_decisions": len(states), "matched_teachers": len(states),
                       "teacher_updated": len(changes), "fields_updated": len(changes),
                       "teacher_unchanged": len(states) - len(changes),
                       "teacher_created": 0, "teacher_deleted": 0, "teacher_merged": 0}
    if run.counts != expected_counts:
        raise TeacherSyncError("Department C counts differ from its actual input and ledger.")
    for change in ledger:
        if CatalogSyncChange.objects.using(database).filter(
                model_label=change.model_label, object_id=change.object_id, pk__gt=change.pk,
                after__has_key="department").exists():
            raise TeacherSyncError("A later department change owns this field, even if its current value is equal.")
    return run, ledger, changes, transitions, source


def rebase_teacher_departments(source_path, review_path, baseline_run, baseline_manifest,
                               department_run, department_source, output_dir, *, database="default"):
    """Carry actual department-only changes into an otherwise unchanged review."""
    from teachers.services.teacher_identity_supplement import _without_symlinks, validate_applied_teacher_run

    for fixed in (source_path, review_path, baseline_manifest, department_source):
        _without_symlinks(fixed)
    source_path, review_path, baseline_manifest, department_source, output = [
        Path(path).expanduser().absolute() for path in
        (source_path, review_path, baseline_manifest, department_source, output_dir)]
    if output.exists() or output.is_symlink():
        raise TeacherSyncError("Rebased source destination already exists.")
    source = load_teacher_source(source_path)
    if source.identity_decisions or source.field_decisions or source.compiled_database_identity:
        raise TeacherSyncError("Rebase requires the original source, not a compiled manifest.")
    original, review_sha = _read_json(review_path, "original portable teacher review")
    with _readonly_rebase_snapshot(database):
        baseline = validate_applied_teacher_run(baseline_run, baseline_manifest, source_path, review_path, database=database)
        baseline_plan = baseline["plan"]
        if (baseline_plan["database_identity"] != database_identity(database)
                or baseline_plan["code_version"] != code_version()):
            raise TeacherSyncError("The zero-write baseline must use this exact target realm and installed producer.")
        _require_zero_profile_writes(baseline_plan)
        if baseline["ledger"]:
            raise TeacherSyncError("A zero-write baseline cannot contain a change ledger.")
        c_run, c_ledger, changes, transitions, c_source = _validate_department_continuation(
            baseline, department_run, department_source, source, database=database)
        rebased = deepcopy(original)
        guard_changes = []
        for index, decision in enumerate(rebased["decisions"]):
            guard_changes.extend(_rewrite_guard_contexts(decision, transitions, index))
        # Prove the complete decision objects changed only at the reported leaves.
        restored = deepcopy(rebased["decisions"])
        for change in guard_changes:
            node = restored[change["decision_index"]]
            for part in change["guard_path"].split("."):
                node = node[int(part)] if isinstance(node, list) else node[part]
            node["department"] = change["before"]["department"]
        if restored != original["decisions"]:
            raise TeacherSyncError("Department rebase changed an unapproved decision field.")
        chain = {"original_review_sha256": review_sha, "original_source_manifest_sha256": source.manifest_sha256,
                 "baseline_run_id": str(baseline["run"].pk), "baseline_validation": baseline["metadata"],
                 "department_run_id": str(c_run.pk), "department_fingerprint": c_run.plan["fingerprint"],
                 "department_ledger_sha256": _ledger_digest(c_ledger),
                 "department_manifest_sha256": c_source.manifest_sha256,
                 "database_identity": database_identity(database), "code_version": code_version()}
        # Keep the complete previous chain if this is another real department update.
        history = rebased.get("department_rebase_chain", [])
        if not isinstance(history, list):
            raise TeacherSyncError("Previous department rebase provenance must be a list.")
        rebased["department_rebase_chain"] = [*history, chain]
        expected_payload = deepcopy(baseline_plan["payload"])
        for teacher_id, change in changes.items():
            expected_payload["identity_state"][teacher_id]["department"] = change["after"]["department"]

        def validate_current(compiled):
            fresh = build_teacher_plan(load_teacher_source(compiled["manifest"]), database=database)
            _require_zero_profile_writes(fresh)
            if fresh["payload"] != expected_payload:
                raise TeacherSyncError("Rebased profile resolution differs beyond the actual C department changes.")
            # File reads are not protected by the database snapshot.
            checked = validate_applied_teacher_run(baseline_run, baseline_manifest, source_path, review_path, database=database)
            if checked["metadata"] != baseline["metadata"]:
                raise TeacherSyncError("The baseline input changed during compilation.")
            from teachers.services.teacher_departments import DepartmentSyncError
            try:
                c_source.verify()
            except DepartmentSyncError as exc:
                raise TeacherSyncError(f"Department source changed during compilation: {exc}") from exc
            return {"zero_write_plan_fingerprint": fresh["fingerprint"], "counts": fresh["payload"]["counts"]}

        report = {"version": 1, "mode": "departments-only", "audit_chain": chain,
                  "guard_transitions": guard_changes, "department_changes": len(changes),
                  "replaced_profile_decisions": [], "supplemented_identity_decisions": 0,
                  "retained_profile_decisions": 0, "original_decision_count": len(original["decisions"]),
                  "postprocess_status": {"baseline": baseline["run"].postprocess_status,
                                         "departments": c_run.postprocess_status},
                  "snapshot_scope": "consistent read-only target state; regenerate a fresh plan before application"}
        return _publish_rebased_review(source_path, review_path, source, review_sha, rebased, output,
                                       report, validate_current, database=database)
