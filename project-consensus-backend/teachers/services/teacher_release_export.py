"""Local export from a verified rehearsal. No evidence files or local UUIDs are shipped."""
from collections import defaultdict
from copy import deepcopy

from core.catalog_sync import content_hash, database_identity, ensure_catalog_ready
from core.models import CatalogSyncRun
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services.teacher_release import (
    CONTEXT, OWNED, SCHEMA, catalog_guard, cleared_fields, context, owner_index, owner_key,
)
from teachers.services.teacher_source import TeacherSyncError, name_tokens
from teachers.services.teacher_sync import _teacher_identifiers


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
    changes, bindings, origins = defaultdict(dict), {}, {}
    watched, namespaces, sources = set(), set(), set()
    for run in _verified_runs(database, run_ids):
        plan, payload = run.plan, run.plan["payload"]
        if run.kind == "teachers":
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
            if key in bindings:
                raise TeacherSyncError("Repeated source creation in rehearsal")
            bindings[key] = {**binding, "observations": []}
        for observation in payload.get("observations", []):
            binding = bindings[_binding_key(observation)]
            if (binding["teacher_id"] != observation["teacher_id"]
                    or content_hash(observation["observation"]) != observation["observation_digest"]):
                raise TeacherSyncError("Inconsistent rehearsal observation")
            binding["observations"].append(observation["observation"])

    if len(namespaces) != 1:
        raise TeacherSyncError("Expected one reviewed teacher namespace")
    namespace = namespaces.pop()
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
                raise TeacherSyncError(f"Missing reviewed historical identity for {pk}")
            rows[pk] = row
        evidence = deepcopy(binding["evidence"])
        for collision in evidence.get("reviewed_source_identifier_collisions", []):
            collision["owner_keys"] = sorted(tokens[x] for x in collision.pop("existing_teacher_ids"))
        for kind, value in evidence["identifiers"].items():
            watched.add(content_hash([kind, value]))
        rows[pk]["bindings"].append({"relation_key": key[0], "context_digest": key[1],
                                     "evidence": evidence, "observations": sorted(binding["observations"], key=content_hash)})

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

    _check_evidence(database, namespace, bindings)
    return {"schema": SCHEMA, "release": release, "namespace": namespace, "source_inventories": sorted(sources),
            "owners": owner_index(original.values(), watched),
            "teachers": sorted(rows.values(), key=lambda row: row["key"])}


def _check_evidence(database, namespace, bindings):
    stored = TeacherSourceBinding.objects.using(database).filter(namespace=namespace, binding_kind="profile")
    ids = {}
    for b in stored:
        key = b.relation_key, b.context_digest
        item = bindings.get(key)
        if not item or item["teacher_id"] != str(b.teacher_id) or item["evidence"] != b.evidence:
            raise TeacherSyncError("Unexpected rehearsal binding")
        ids[b.pk] = key
    expected = {(key, content_hash(v)) for key, b in bindings.items() for v in b["observations"]}
    observed = TeacherAppointmentEvidence.objects.using(database).filter(binding__in=stored)
    actual = {(ids[o.binding_id], o.observation_digest) for o in observed}
    if (len(ids) != len(bindings) or expected != actual
            or any(content_hash(o.observation) != o.observation_digest for o in observed)):
        raise TeacherSyncError("Incomplete rehearsal bindings or observations")
