"""Apply a reviewed release without loading the crawler, raw rosters or audit archive."""
from collections import defaultdict
from copy import copy, deepcopy

from django.db import connections

from core.catalog_sync import (
    assert_reviewed_plan, catalog_transaction, commit_cache, content_hash,
    ensure_catalog_ready, seal_plan,
)
from core.models import CatalogSyncRun
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services.teacher_release import CONTEXT, catalog_guard, owner_index, owner_key, verify_directory_creations
from teachers.services.teacher_source import TeacherSyncError, name_tokens
from teachers.services.teacher_sync import _teacher_identifiers, write_teacher_plan
from teachers.services.teachers_stats import invalidate_teacher_directory


def _resolve(teachers, data):
    """Reconstruct the pre-release identity when a field has already been applied."""
    index = defaultdict(list)
    for pk, teacher in teachers.items():
        index[teacher.name, teacher.email, teacher.department].append(pk)
    original = teachers.copy()
    names = {pk: set(name_tokens(t.name)) for pk, t in teachers.items()}
    matched, conflicts = {}, []
    for row in data["teachers"]:
        name, email, department = (row["identity"][f] for f in CONTEXT)
        units = {department, row["after"].get("department", department)}
        candidates = [pk for unit in units for pk in index[name, email, unit]]
        if len(candidates) != 1:
            conflicts.append(f"{row['key']}: {len(candidates)} matching records")
            continue
        pk = candidates[0]
        prior = copy(teachers[pk])
        for field, value in row["before"].items():
            if getattr(prior, field) not in (value, row["after"][field]):
                conflicts.append(f"{pk}: {field} changed outside this release")
            setattr(prior, field, value)
        if pk in matched or owner_key(prior) != row["key"]:
            conflicts.append(f"{pk}: conflicting or changed identity")
        if row["origin"] == "directory":
            if not any(_teacher_identifiers(prior).values()):
                conflicts.append(f"{pk}: no strong identifier")
        else:
            if catalog_guard(prior) != row["catalog_guard"]:
                conflicts.append(f"{pk}: historical profile drift")
            aliases = [names[pk]]
            aliases.extend(set(name_tokens(b["evidence"]["source_name"])) for b in row["bindings"])
            if any(uid != pk and any(a and a <= other for a in aliases) for uid, other in names.items()):
                conflicts.append(f"{pk}: another teacher matches a historical name")
        matched[pk] = row
        original[pk] = prior
    if conflicts:
        raise TeacherSyncError("\n".join(conflicts))

    owners = owner_index(original.values(), data["owners"])
    changed = [key for key, expected in data["owners"].items() if owners[key] != expected]
    if changed:
        raise TeacherSyncError(f"Identifier ownership changed: {', '.join(changed)}")
    keys = defaultdict(list)
    for pk, teacher in original.items():
        keys[owner_key(teacher)].append(pk)
    return matched, keys


def _evidence(entry, owners):
    evidence = deepcopy(entry["evidence"])
    for collision in evidence.get("reviewed_source_identifier_collisions", []):
        keys = collision.pop("owner_keys")
        if any(len(owners[key]) != 1 for key in keys):
            raise TeacherSyncError("Ambiguous owner in a reviewed source collision")
        collision["existing_teacher_ids"] = sorted(owners[key][0] for key in keys)
    return evidence


def _plan_sources(matched, owners, namespace, sha, database):
    existing = TeacherSourceBinding.objects.using(database).filter(namespace=namespace, binding_kind="profile")
    stored = {(b.relation_key, b.context_digest): b for b in existing}
    observed = set()
    for record in TeacherAppointmentEvidence.objects.using(database).filter(binding__in=existing).iterator():
        if content_hash(record.observation) != record.observation_digest:
            raise TeacherSyncError(f"Observation drift: {record.pk}")
        observed.add((record.binding_id, record.observation_digest))

    bindings, observations = [], []
    allowed = defaultdict(set)
    for pk, row in matched.items():
        for entry in row["bindings"]:
            relation, context = entry["relation_key"], entry["context_digest"]
            allowed[relation].add(pk)
            bound = stored.get((relation, context))
            if not bound and entry.get("requires_existing"):
                raise TeacherSyncError(f"Missing required source binding for {pk}")
            if any((bound.pk, digest) not in observed for digest in entry.get("required_observations", ())):
                raise TeacherSyncError(f"Missing required appointment evidence for {pk}")
            evidence = _evidence(entry, owners)
            if bound:
                if str(bound.teacher_id) != pk or bound.evidence != evidence:
                    raise TeacherSyncError(f"Binding ownership or evidence changed: {bound.pk}")
            else:
                bindings.append(dict(namespace=namespace, relation_key=relation, binding_kind="profile",
                                     context_digest=context, teacher_id=pk, evidence=evidence))
            for body in entry["observations"]:
                digest = content_hash(body)
                if not bound or (bound.pk, digest) not in observed:
                    observations.append(dict(relation_key=relation, context_digest=context, teacher_id=pk,
                                             source_sha256=sha, observation_digest=digest, observation=body))
    for binding in stored.values():
        if binding.relation_key in allowed and str(binding.teacher_id) not in allowed[binding.relation_key]:
            raise TeacherSyncError(f"Unexpected owner of source relation: {binding.pk}")
    ids = {key: b.pk for key, b in stored.items() if key[0] in allowed}
    return bindings, observations, ids


def _plan(data, sha, teachers, database):
    matched, owners = _resolve(teachers, data)
    verify_directory_creations(matched, database)
    bindings, observations, ids = _plan_sources(matched, owners, data["namespace"], sha, database)
    profiles, departments = [], []
    updated = set()
    for pk, row in matched.items():
        pending = {f for f, val in row["after"].items() if getattr(teachers[pk], f) != val}
        if pending:
            updated.add(pk)
        for fields, section in ((pending - {"department"}, profiles), (pending & {"department"}, departments)):
            if fields:
                section.append({"teacher_id": pk, "before": {f: row["before"][f] for f in fields},
                                "after": {f: row["after"][f] for f in fields},
                                "evidence": {"release_sha256": sha, "target_key": row["key"]}})
    counts = dict(matched_teachers=len(matched), teacher_updated=len(updated),
                  fields_updated=sum(len(c["after"]) for c in profiles) + len(departments),
                  departments_updated=len(departments), bindings_created=len(bindings),
                  observations_created=len(observations), teacher_created=0, teacher_deleted=0, teacher_merged=0)
    previous = CatalogSyncRun.objects.using(database).filter(
        status="applied", plan__source__namespace=data["namespace"],
        plan__source__release=data["release"], plan__source__release_sha256__isnull=False,
    ).values_list("plan__source__release_sha256", "postprocess_status")
    for checksum, status in previous:
        if checksum != sha:
            raise TeacherSyncError("This release name already identifies a different file")
        if status not in {"completed", "not_required"}:
            raise TeacherSyncError("Database already committed. Resolve unfinished cache processing first.")
        if updated or bindings or observations:
            raise TeacherSyncError("An applied release has drifted. Review a forward correction.")
    source = {"release": data["release"], "namespace": data["namespace"], "release_sha256": sha}
    payload = {"identity_state": {pk: row["key"] for pk, row in matched.items()},
               "existing_bindings": content_hash(sorted((k, str(v)) for k, v in ids.items())),
               "changes": profiles, "departments": departments, "bindings": bindings,
               "observations": observations, "counts": counts}
    return seal_plan("teacher_release", database, source, payload), ids


def _write(plan, teachers, binding_ids, database):
    # Keep department-only ledgers compatible with catalog_verify and compensate_catalog.
    payload = plan["payload"]
    source = {**plan["source"], "release_plan": plan["fingerprint"]}
    runs = []
    for kind, changes in (("teachers", payload["changes"]), ("teacher_departments", payload["departments"])):
        part = {"changes": changes}
        counts = {"teacher_updated": len(changes), "fields_updated": sum(len(c["after"]) for c in changes)}
        if kind == "teachers":
            part.update(bindings=payload["bindings"], observations=payload["observations"])
            counts.update(bindings_created=len(part["bindings"]), observations_created=len(part["observations"]))
        if not any(counts.values()):
            continue
        subplan = seal_plan(kind, database, source, {**part, "counts": counts})
        run = write_teacher_plan(subplan, teachers, binding_ids, database)
        commit_cache(run, invalidate_teacher_directory, database)
        runs.append(run)
    return runs


def sync_release(data, sha, database="default", reviewed=None):
    ensure_catalog_ready(database)
    teachers = Teacher.objects.using(database).order_by("pk")
    if reviewed is None:
        plan, _ = _plan(data, sha, {str(t.pk): t for t in teachers}, database)
        return plan, []
    with catalog_transaction(database, protect_teacher_identity=True):
        locked = teachers.filter(pk__in=reviewed["payload"]["identity_state"])
        if connections[database].vendor == "postgresql":
            locked = locked.select_for_update(no_key=True, nowait=True)
        else:
            locked = locked.select_for_update()
        targets = {str(t.pk): t for t in locked}
        # Check competing identifiers outside the write set as well.
        current = {str(t.pk): t for t in teachers}
        plan, ids = _plan(data, sha, current, database)
        assert_reviewed_plan(reviewed, plan)
        runs = _write(plan, targets, ids, database)
    for run in runs:
        run.refresh_from_db(using=database, fields=["postprocess_status", "postprocess_error"])
    return plan, runs
