"""Local export from a verified rehearsal. No evidence files or local UUIDs are shipped."""
from collections import defaultdict
from copy import deepcopy

from core.catalog_sync import content_hash, database_identity, ensure_catalog_ready
from core.models import CatalogSyncRun
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services.teacher_release import (
    CONTEXT, OWNED, SCHEMA, catalog_guard, cleared_fields, context, owner_index, owner_key,
    validate_release, verify_directory_creations,
)
from teachers.services.teacher_source import TeacherSyncError, name_tokens
from teachers.services.teacher_sync import _teacher_identifiers, prior_evidence_digest


def _verified_runs(database, run_ids):
    identity = database_identity(database)
    runs = CatalogSyncRun.objects.using(database).filter(pk__in=run_ids).order_by("created_at")
    if not run_ids or runs.count() != len(run_ids):
        raise TeacherSyncError("Select distinct, existing rehearsal runs")
    for run in runs.iterator(chunk_size=1):
        plan = run.plan
        if (run.kind not in {"teachers", "teacher_departments"} or run.status != "applied"
                or run.postprocess_status not in {"completed", "not_required"}
                or type(plan["version"]) is not int or plan["version"] != 1
                or plan["database_identity"] != identity or plan["kind"] != run.kind
                or (run.kind == "teachers" and "files" not in plan["source"])
                or content_hash({k: v for k, v in plan.items() if k != "fingerprint"}) != plan["fingerprint"]):
            raise TeacherSyncError(f"Unverified rehearsal run: {run.pk}")
        expected = {c["teacher_id"]: (c["before"], c["after"]) for c in plan["payload"]["changes"]}
        changes = run.changes.using(database).filter(model_label=Teacher._meta.label_lower)
        actual = {c.object_id: (c.before, c.after) for c in changes}
        if (len(expected) != len(changes) or len(expected) != len(plan["payload"]["changes"])
                or expected != actual or any(c.compensated_fields for c in changes)):
            raise TeacherSyncError(f"Rehearsal ledger differs from approved changes: {run.pk}")
        yield run


def _binding_key(entry):
    return entry["relation_key"], entry["context_digest"]


def build_release(baseline, run_ids, release, database="default"):
    """Join approved changes to the pre-sync catalog and verify the complete final state."""
    ensure_catalog_ready(database)
    original = {}
    for pk, snapshot in baseline["teachers.Teacher"].items():
        if str(snapshot["id"]) != pk:
            raise TeacherSyncError("Snapshot identity differs from its row key")
        original[pk] = Teacher(id=pk, **{k: snapshot[k] for k in (*CONTEXT, *OWNED)})
    tokens = {pk: owner_key(t) for pk, t in original.items()}
    changes, origins = defaultdict(dict), {}
    created, added, reused = {}, {}, {}
    prior_sha = None
    watched, namespaces, sources = set(), set(), set()
    for run in _verified_runs(database, run_ids):
        plan, payload = run.plan, run.plan["payload"]
        if run.kind == "teachers":
            if prior_sha is None:
                prior_sha = payload.get("prior_evidence_sha256", prior_evidence_digest([], []))
            namespaces.add(plan["source"]["namespace"])
            sources.add(content_hash(plan["source"]["files"]))
        for origin in ("legacy_seed", "legacy_course"):
            for pk, state in payload.get(f"review_{origin}_state", {}).items():
                origins[pk] = origin
                watched.add(content_hash(["name", name_tokens(original[pk].name)]))
                for owner in state["identifier_owners"]:
                    watched.add(content_hash([owner["kind"], owner["value"]]))
        for item in payload["changes"]:
            pk = item["teacher_id"]
            for field, value in item["after"].items():
                if field not in OWNED or (field == "department") != (run.kind == "teacher_departments"):
                    raise TeacherSyncError(f"Protected field in rehearsal: {field}")
                previous = changes[pk].get(field, getattr(original[pk], field))
                if previous != item["before"][field]:
                    raise TeacherSyncError(f"Inconsistent history for {pk}.{field}")
                changes[pk][field] = value
        for binding in payload.get("bindings", []):
            key = _binding_key(binding)
            if key in created:
                raise TeacherSyncError("Repeated source creation in rehearsal")
            created[key] = binding
        for observation in payload.get("observations", []):
            ref = _binding_key(observation), observation["observation_digest"]
            if ref in added or content_hash(observation["observation"]) != observation["observation_digest"]:
                raise TeacherSyncError("Inconsistent rehearsal observation")
            added[ref] = observation
        for ref in payload.get("reused_observations", []):
            reused[_binding_key(ref), ref["observation_digest"]] = ref

    if len(namespaces) != 1:
        raise TeacherSyncError("Expected one reviewed teacher namespace")
    namespace = namespaces.pop()
    bindings = _verified_bindings(database, namespace, created, added, reused, prior_sha)
    rows = {}
    for key, binding in sorted(bindings.items()):
        pk = binding["teacher_id"]
        initial = original[pk]
        if pk not in rows:
            after = changes.get(pk, {})
            row = {"key": tokens[pk], "origin": origins.get(pk, "directory"), "identity": context(initial),
                   "before": {k: getattr(initial, k) for k in after}, "after": after, "bindings": []}
            if clears := cleared_fields(after):
                row["clears"] = clears
            if pk in origins:
                row["catalog_guard"] = catalog_guard(initial)
            elif not any(_teacher_identifiers(initial).values()):
                row.update(origin="course_directory", catalog_guard=catalog_guard(initial))
                watched.add(content_hash(["name", name_tokens(initial.name)]))
            rows[pk] = row
        evidence = deepcopy(binding["evidence"])
        for collision in evidence.get("reviewed_source_identifier_collisions", []):
            collision["owner_keys"] = sorted(tokens[x] for x in collision.pop("existing_teacher_ids"))
        for kind, value in evidence["identifiers"].items():
            watched.add(content_hash([kind, value]))
        entry = {"relation_key": key[0], "context_digest": key[1], "evidence": evidence,
                 "observations": sorted(binding["observations"], key=content_hash)}
        if binding.get("requires_existing"):
            entry["requires_existing"] = True
        if required := binding.get("required_observations"):
            entry["required_observations"] = sorted(required)
        rows[pk]["bindings"].append(entry)

    current = {str(t.pk): t for t in Teacher.objects.using(database).all()}
    if set(current) != set(original) or not changes.keys() <= rows.keys():
        raise TeacherSyncError("Snapshot, reviewed identities and rehearsal database do not agree")
    for pk, teacher in current.items():
        for field in (*CONTEXT, *OWNED):
            expected = changes.get(pk, {}).get(field, getattr(original[pk], field))
            if getattr(teacher, field) != expected:
                raise TeacherSyncError(f"Rehearsal drift for {pk}.{field}")
        if pk in rows:
            for state in (original[pk], teacher):
                watched.update(content_hash([k, v]) for k, v in _teacher_identifiers(state).items() if v)

    data = {"schema": SCHEMA, "release": release, "namespace": namespace, "source_inventories": sorted(sources),
            "owners": owner_index(original.values(), watched),
            "teachers": sorted(rows.values(), key=lambda row: row["key"])}
    validate_release(data)
    verify_directory_creations(rows, database)
    return data


def _verified_bindings(database, namespace, created, added, reused, prior_sha):
    """Reconcile the rehearsal with its sealed starting state. Export only referenced contexts."""
    stored = TeacherSourceBinding.objects.using(database).filter(namespace=namespace, binding_kind="profile")
    by_id = {b.pk: b for b in stored}
    old_bindings, old_observations = [], []
    for b in by_id.values():
        item = created.get((b.relation_key, b.context_digest))
        if item is None:
            old_bindings.append(b)
        elif item["teacher_id"] != str(b.teacher_id) or item["evidence"] != b.evidence:
            raise TeacherSyncError("Rehearsal binding differs from its creation plan")

    requested = {**reused, **added}
    result = {}
    for obs in TeacherAppointmentEvidence.objects.using(database).filter(binding__in=stored).iterator():
        b = by_id[obs.binding_id]
        key = b.relation_key, b.context_digest
        ref = key, obs.observation_digest
        if content_hash(obs.observation) != obs.observation_digest:
            raise TeacherSyncError("Rehearsal observation digest mismatch")
        if ref not in added:
            old_observations.append((str(b.pk), obs.observation_digest, obs.source_sha256))
        item = requested.pop(ref, None)
        if item is None:
            continue
        if item["teacher_id"] != str(b.teacher_id) or (ref in added and item["source_sha256"] != obs.source_sha256):
            raise TeacherSyncError("Rehearsal observation owner or source changed")
        entry = result.setdefault(key, {"teacher_id": str(b.teacher_id), "evidence": b.evidence, "observations": []})
        if key not in created:
            entry["requires_existing"] = True
        if ref not in added:
            entry.setdefault("required_observations", []).append(obs.observation_digest)
        entry["observations"].append(obs.observation)

    if requested or not created.keys() <= result.keys():
        raise TeacherSyncError("Incomplete rehearsal bindings or observations")
    if prior_evidence_digest(old_bindings, old_observations) != prior_sha:
        raise TeacherSyncError("Pre-existing rehearsal evidence changed")
    return result
