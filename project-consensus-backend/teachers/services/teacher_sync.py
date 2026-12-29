"""Reviewed, additive teacher profile synchronization; never creates teachers."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from typing import Any

from django.core.exceptions import ValidationError
from django.db import connections
from django.utils import timezone

from core.catalog_sync import (
    assert_reviewed_plan, begin_run, catalog_transaction, commit_cache,
    database_identity, ensure_catalog_ready, finalize_run, record_change, seal_plan,
)
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services.teacher_source import (
    PROFILE_FIELDS, TeacherSource, TeacherSourceRecord, TeacherSyncError,
    canonical_url, digest, email_identifier, name_tokens, _external_id, teacher_review_features,
)
from teachers.services.teachers_stats import invalidate_teacher_directory


def _review_value_equal(actual, expected):
    """Compare reviewed JSON values without bool/int or nested coercion."""
    if type(actual) is not type(expected):
        return False
    if isinstance(actual, list):
        return len(actual) == len(expected) and all(_review_value_equal(a, b) for a, b in zip(actual, expected, strict=True))
    if isinstance(actual, dict):
        return actual.keys() == expected.keys() and all(_review_value_equal(actual[key], expected[key]) for key in actual)
    return actual == expected


def _teacher_identifiers(teacher: Teacher) -> dict[str, str]:
    return {"email": email_identifier(teacher.email), "profile_url": canonical_url(teacher.profile_url) if teacher.profile_url else "",
            "orcid": teacher.orcid_id.strip(), "scopus": teacher.scopus_id.strip(), "researcherid": teacher.researcherid_id.strip()}


def _binding_key(record: TeacherSourceRecord) -> tuple[str, str]:
    return record.relation_key, record.context_digest


def prior_evidence_digest(bindings, observations):
    """Seal the local evidence that must survive the next refresh unchanged."""
    owners = sorted((str(b.pk), b.relation_key, b.context_digest, str(b.teacher_id), digest(b.evidence))
                    for b in bindings)
    return digest([owners, sorted(observations)])


def _identity_decision(source: TeacherSource, record: TeacherSourceRecord) -> dict[str, Any] | None:
    decision = source.identity_decisions.get(record.source_key)
    if record.source_key not in source.identity_decisions:
        return None
    if not isinstance(decision, dict) or not isinstance(decision.get("reason"), str) or not decision["reason"].strip() or not decision.get("teacher_id"):
        raise TeacherSyncError(f"Invalid or stale identity decision for {record.source_key}")
    if "raw_digests" in decision:
        digests = decision["raw_digests"]
        if ("raw_digest" in decision or source.compiled_database_identity is None
                or not isinstance(digests, list) or len(digests) < 2
                or any(not isinstance(value, str) or not value for value in digests)
                or digests != sorted(set(digests)) or record.raw_digest not in digests):
            raise TeacherSyncError(f"Invalid or stale context-variant identity decision for {record.source_key}")
    elif decision.get("raw_digest") != record.raw_digest:
        raise TeacherSyncError(f"Invalid or stale identity decision for {record.source_key}")
    return decision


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


def _validate_context_variant_decisions(source):
    contexts = defaultdict(list)
    for record in source.records:
        contexts[record.source_key].append(record)
    for key, decision in source.identity_decisions.items():
        if not isinstance(decision, dict) or "raw_digests" not in decision:
            continue
        rows = contexts.get(key, [])
        for record in rows:
            _identity_decision(source, record)
        members = _context_variant_members(rows)
        if (decision.get("context_selectors") != members
                or decision["raw_digests"] != sorted({record.raw_digest for record in rows})):
            raise TeacherSyncError("Reviewed source context variants do not cover the complete current source context.")


def _source_identifier_collisions(records: tuple[TeacherSourceRecord, ...]) -> dict[tuple[str, str], dict[str, Any]]:
    """Keep a unique legacy owner from legitimizing a shared current identifier.

    Name tokens are only an ambiguity signal here, never a matching rule. Two
    published names may be genuine aliases, but deciding that requires a review
    tied to each immutable source record, rather than the directory's mailbox.
    """
    owners: dict[tuple[str, str], list[TeacherSourceRecord]] = defaultdict(list)
    for record in records:
        for kind in ("email", "orcid", "scopus", "researcherid"):
            value = record.identifiers.get(kind)
            if value:
                owners[kind, value].append(record)
    collisions = {}
    for key, rows in sorted(owners.items()):
        if len({name_tokens(record.name) for record in rows}) <= 1:
            continue
        kind, value = key
        collisions[key] = {
            "kind": kind, "value": value,
            "reason_code": "source_identifier_conflicting_names",
            "names": sorted({record.name for record in rows}),
            "occurrences": sorted(({
                "source_key": record.source_key, "raw_digest": record.raw_digest,
                "file": record.file, "row": record.row, "name": record.name,
                "department": record.department,
            } for record in rows), key=lambda item: (item["file"], item["row"], item["raw_digest"])),
        }
    return collisions


def build_teacher_plan(source: TeacherSource, *, database: str = "default") -> dict[str, Any]:
    ensure_catalog_ready(database)
    if source.compiled_database_identity is not None and source.compiled_database_identity != database_identity(database):
        raise TeacherSyncError("Reviewed teacher source was compiled for another database; compile the portable review on this target.")
    _validate_context_variant_decisions(source)
    teachers = {str(t.pk): t for t in Teacher.objects.using(database).all().order_by("id")}
    identifiers: dict[tuple[str, str], list[str]] = defaultdict(list)
    names: dict[tuple[str, ...], list[str]] = defaultdict(list)
    source_profile_names = defaultdict(set)
    source_profile_records = defaultdict(list)
    for record in source.records:
        profile = canonical_url(record.fields["profile_url"]) if record.fields.get("profile_url") else ""
        if profile:
            # Shared reference fields remain ambiguous even when their URL
            # is ineligible as an automatic identity identifier.
            source_profile_names[profile].add(name_tokens(record.name))
            source_profile_records[profile].append(record)
    shared_profiles = {url for url, people in source_profile_names.items() if len(people) > 1}
    for teacher_id, teacher in teachers.items():
        names[name_tokens(teacher.name)].append(teacher_id)
        for kind, value in _teacher_identifiers(teacher).items():
            if value:
                identifiers[kind, value].append(teacher_id)
    source_identifier_collisions = _source_identifier_collisions(source.records)
    for key, collision in source_identifier_collisions.items():
        collision["existing_teacher_ids"] = sorted(identifiers.get(key, []))
    binding_rows = list(TeacherSourceBinding.objects.using(database).filter(namespace=source.namespace, binding_kind="profile"))
    from teachers.services.teacher_legacy_seed import resolve_legacy_seed, validate_legacy_holds
    legacy_targets = validate_legacy_holds(source.identity_decisions, source.field_decisions)
    from teachers.services.teacher_legacy_course import resolve_legacy_course
    course_targets = validate_legacy_holds(source.identity_decisions, source.field_decisions, locator_key="target_legacy_course")
    course_state = {}
    if course_targets and (source.compiled_database_identity is None or not source.historical_course_records):
        raise TeacherSyncError("Historical course decisions require compiled target-bound verified attachments.")
    legacy_state, legacy_cache = {}, {}
    if legacy_targets and (source.compiled_database_identity is None or not source.historical_seed_records):
        raise TeacherSyncError("Historical seed decisions require compiled target-bound verified attachments.")
    reviewed_binding_state = []
    binding_decisions = [*source.identity_decisions.values(),
                        *(decision for decisions in source.field_decisions.values() if isinstance(decisions, dict) for decision in decisions.values())]
    if source.compiled_database_identity is None and any(isinstance(decision, dict) and "target_binding_refs" in decision for decision in binding_decisions):
        raise TeacherSyncError("Binding-located teacher decisions require a compiled target-bound source.")
    if source.compiled_database_identity is not None:
        teacher_review_features(source.identity_decisions, source.field_decisions)
        # A target-bound file is still a preview input, not a durable approval
        # of changed identity owners. Recheck the portable guards on every plan.
        from teachers.services.teacher_review import CONTEXT_FIELDS, _resolve_target, _review_binding_states, _target_binding_keys
        owners = {key: set(ids) for key, ids in identifiers.items()}
        contexts = {teacher_id: {field: getattr(teacher, field) for field in CONTEXT_FIELDS}
                    for teacher_id, teacher in teachers.items()}
        guards = [(str(decision.get("teacher_id", "")), decision) for decision in source.identity_decisions.values()]
        guards.extend((teacher_id, decision) for teacher_id, decisions in source.field_decisions.items() for decision in decisions.values())
        reviewed_keys = {key for _, decision in guards for key in _target_binding_keys(decision)}
        binding_states = _review_binding_states(binding_rows, reviewed_keys)
        for expected_id, decision in guards:
            if "target_legacy_course" in decision:
                resolved_id, state = resolve_legacy_course(decision, records=source.historical_course_records,
                    teachers=teachers, source_records=source.records, owners=owners, bindings=binding_rows, cache=legacy_cache)
                course_state[resolved_id] = state
            elif "target_legacy_seed" in decision:
                resolved_id, state = resolve_legacy_seed(decision, records=source.historical_seed_records,
                    teachers=teachers, source_records=source.records, owners=owners, bindings=binding_rows, cache=legacy_cache)
                legacy_state[resolved_id] = state
            else:
                resolved_id, _ = _resolve_target(decision, owners, contexts, binding_states)
            if resolved_id != expected_id:
                raise TeacherSyncError("Portable target identity changed after compilation; review and compile again.")
        reviewed_binding_state = [binding_states[key][0] for key in sorted(reviewed_keys)]
    bindings = {(b.relation_key, b.context_digest): b for b in binding_rows}
    observations = {}
    existing_observations = TeacherAppointmentEvidence.objects.using(database).filter(
        binding__namespace=source.namespace, binding__binding_kind="profile",
    ).values_list("binding_id", "observation_digest", "observation", "source_sha256")
    for binding_id, stored_digest, body, source_sha in existing_observations.iterator(chunk_size=500):
        if digest(body) != stored_digest:
            raise TeacherSyncError(f"Stored observation digest mismatch for binding {binding_id}: {stored_digest}")
        observations[binding_id, stored_digest] = source_sha
    unknown_decisions = set(source.identity_decisions) - {record.source_key for record in source.records}
    if unknown_decisions:
        raise TeacherSyncError(f"Identity decisions refer to unknown source keys: {sorted(unknown_decisions)}")
    matched: dict[str, list[tuple[TeacherSourceRecord, dict[str, Any]]]] = defaultdict(list)
    deferred: list[dict[str, Any]] = []
    identity_state = {}
    for record in source.records:
        strong_matches, conflicts = [], []
        record_identifier_collisions = []
        collision_candidates = set()
        for kind, value in record.identifiers.items():
            if value:
                collision = source_identifier_collisions.get((kind, value))
                if collision:
                    record_identifier_collisions.append(collision)
                    collision_candidates.update(collision["existing_teacher_ids"])
                    conflicts.append(f"source {kind} identifier has conflicting published names")
                    # Even another independent identifier does not silently
                    # resolve source disagreement. An explicit review must
                    # address this particular raw record before it can bind.
                    continue
                if kind == "profile_url" and value in shared_profiles:
                    continue
                candidates = identifiers.get((kind, value), [])
                if len(candidates) > 1:
                    conflicts.append(f"duplicate {kind} identifier")
                elif candidates:
                    strong_matches.append((kind, candidates[0]))
        ids = {teacher_id for _, teacher_id in strong_matches}
        binding = bindings.get(_binding_key(record))
        decision = _identity_decision(source, record)
        if binding:
            ids.add(str(binding.teacher_id))
        if decision:
            target_id = str(decision["teacher_id"])
            if target_id not in teachers:
                raise TeacherSyncError(f"Reviewed teacher does not exist: {target_id}")
            if binding and str(binding.teacher_id) != target_id:
                conflicts.append("existing source binding points to a different teacher")
        else:
            target_id = next(iter(ids)) if len(ids) == 1 else ""
            if len(ids) > 1:
                conflicts.append("strong identifiers disagree")
        if target_id:
            teacher = teachers[target_id]
            existing_ids = _teacher_identifiers(teacher)
            for kind, value in record.identifiers.items():
                if value and existing_ids.get(kind) and value != existing_ids[kind]:
                    # A newly verified profile URL may replace an old URL. An email or
                    # external person identifier mismatch requires explicit review.
                    if kind != "profile_url":
                        conflicts.append(f"contradicting {kind}")
            if name_tokens(record.name) != name_tokens(teacher.name):
                conflicts.append("name tokens differ")
            if any(field in record.conflicts for field in ("orcid_id", "scopus_id", "researcherid_id")):
                conflicts.append("source person identifiers conflict")
        if decision and not (binding and str(binding.teacher_id) != target_id):
            # Explicit decisions are tied to the entire immutable source record.
            # They permit a documented alias/changed identifier, never rebinding.
            conflicts = []
        if not target_id or conflicts:
            reasons = conflicts or ["no unique strong identifier or reviewed binding"]
            if any(issue.get("reason_code") == "profile_reference_not_automatic_identity"
                   for issue in record.observation.get("validation_issues", [])):
                reasons = [*reasons, "profile reference is not eligible for automatic identity"]
            deferred.append({"source_key": record.source_key, "file": record.file, "row": record.row,
                             "raw_digest": record.raw_digest, "identifiers": record.identifiers,
                             "name": record.name, "department": record.department,
                             "reason": reasons,
                             "candidates": sorted(ids | collision_candidates | set(names.get(name_tokens(record.name), []))),
                             "source_identifier_collisions": record_identifier_collisions})
            continue
        evidence = {"method": "reviewed" if decision else "binding" if binding else "unique_strong_identifier",
                    "identifiers": {kind: value for kind, value in record.identifiers.items() if value},
                    "matched_kinds": sorted(kind for kind, teacher_id in strong_matches if teacher_id == target_id),
                    "source_key": record.source_key, "raw_digest": record.raw_digest,
                    "source_name": record.name, "source_department": record.department,
                    "field_presence": record.presence}
        if decision:
            evidence["review_reason"] = decision["reason"]
            if record_identifier_collisions:
                evidence["reviewed_source_identifier_collisions"] = record_identifier_collisions
        matched[target_id].append((record, evidence))
        teacher = teachers[target_id]
        identity_state[target_id] = {"name": teacher.name, "email": teacher.email, "department": teacher.department,
                                     "identifiers": _teacher_identifiers(teacher)}

    # Even explicit decisions cannot let one source context identify two people.
    contexts = defaultdict(set)
    for teacher_id, rows in matched.items():
        for record, _ in rows:
            contexts[_binding_key(record)].add(teacher_id)
    collided = {key for key, ids in contexts.items() if len(ids) > 1}
    if collided:
        for teacher_id, rows in list(matched.items()):
            keep = []
            for record, evidence in rows:
                if _binding_key(record) in collided:
                    deferred.append({"source_key": record.source_key, "raw_digest": record.raw_digest,
                                     "file": record.file, "row": record.row, "name": record.name,
                                     "department": record.department, "identifiers": record.identifiers,
                                     "reason": ["source context resolves to multiple teachers"],
                                     "candidates": sorted(contexts[_binding_key(record)])})
                else:
                    keep.append((record, evidence))
            if keep:
                matched[teacher_id] = keep
            else:
                del matched[teacher_id]
                del identity_state[teacher_id]

    # Different published aliases can point to one real personal page. Keep
    # ambiguous URLs out of identity matching above; only after every source
    # occurrence resolves independently to one existing Teacher may the URL
    # become a profile-field candidate. An unresolved occurrence, two target
    # UUIDs or profile-only evidence keeps the conservative shared-URL guard.
    independent_profile_owners = {}
    for teacher_id, rows in matched.items():
        for record, evidence in rows:
            independently_owned = any(kind != "profile_url" for kind in evidence["matched_kinds"])
            # A source alias can share an otherwise uniquely owned legacy
            # identifier only after this exact raw occurrence was reviewed.
            # Every occurrence still has to resolve to one UUID below; this
            # cannot authorize an unresolved name or a multi-owner legacy ID.
            reviewed_owned = any(collision["existing_teacher_ids"] == [teacher_id]
                                 for collision in evidence.get("reviewed_source_identifier_collisions", []))
            if independently_owned or reviewed_owned:
                independent_profile_owners[record.file, record.row] = teacher_id
    for url in tuple(shared_profiles):
        owners = [independent_profile_owners.get((record.file, record.row))
                  for record in source_profile_records[url]]
        if None not in owners and len(set(owners)) == 1:
            shared_profiles.remove(url)

    unknown_field_targets = set(source.field_decisions) - set(matched)
    if unknown_field_targets:
        raise TeacherSyncError(f"Field decisions refer to unmatched teachers: {sorted(unknown_field_targets)}")
    changes, observation_creates, field_conflicts = [], [], []
    binding_plans: dict[tuple[str, str], dict[str, Any]] = {}
    observation_plans = set()
    reused = set()
    for teacher_id, source_records in sorted(matched.items()):
        teacher = teachers[teacher_id]
        values: dict[str, dict[str, Any]] = defaultdict(dict)
        candidate_sources = defaultdict(set)
        shared_profile_conflicts = []
        for record, evidence in source_records:
            for field, value in record.fields.items():
                if field == "profile_url" and canonical_url(value) in shared_profiles:
                    if teacher.profile_url != value:
                        shared_profile_conflicts.append({"teacher_id": teacher_id, "field": field, "values": [value],
                                                "source_keys": [record.source_key],
                                                "reason": "shared profile URL lacks independently confirmed single-target attribution",
                                                "reason_code": "shared_profile_single_target_not_proven"})
                    continue
                for candidate in record.conflicts.get(field, [value]):
                    candidate_digest = digest(candidate)
                    values[field][candidate_digest] = candidate
                    candidate_sources[field, candidate_digest].add(record.source_key)
            key = _binding_key(record)
            binding = bindings.get(key)
            binding_data = {"namespace": source.namespace, "relation_key": record.relation_key,
                            "binding_kind": "profile", "context_digest": record.context_digest,
                            "teacher_id": teacher_id, "evidence": evidence}
            if not binding:
                # Keep the first occurrence's evidence for this unique context.
                planned = binding_plans.setdefault(key, binding_data)
                if planned["teacher_id"] != teacher_id:
                    raise TeacherSyncError("One source context resolves to multiple teachers")
            observation_digest = digest(record.observation)
            observation_key = (key, observation_digest)
            exists = binding and (binding.pk, observation_digest) in observations
            if exists:
                reused.add((teacher_id, *key, observation_digest))
            elif observation_key not in observation_plans:
                observation_plans.add(observation_key)
                observation_creates.append({"relation_key": record.relation_key, "context_digest": record.context_digest,
                                            "source_sha256": source.manifest_sha256, "observation_digest": observation_digest,
                                            "observation": record.observation, "teacher_id": teacher_id})
        before, after = {}, {}
        decisions = source.field_decisions.get(teacher_id, {})
        if not isinstance(decisions, dict):
            raise TeacherSyncError(f"field_decisions for {teacher_id} must be an object")
        record_keys = {r.source_key for r, _ in source_records}
        retained_fields = set()
        for field in sorted(set(values) | set(decisions)):
            if field not in PROFILE_FIELDS:
                raise TeacherSyncError(f"Field is protected or unknown: {field}")
            candidates = list(values.get(field, {}).values())
            decision = decisions.get(field)
            if field in decisions:
                if not isinstance(decision, dict) or "value" not in decision or not isinstance(decision.get("reason"), str) or not decision["reason"].strip() or not isinstance(decision.get("source_keys"), list) or not decision["source_keys"] or not set(decision["source_keys"]).issubset(record_keys):
                    raise TeacherSyncError(f"Invalid field decision: {teacher_id}.{field}")
                value = decision["value"]
                if decision.get("retain") is True:
                    if decision.get("clear") is True or "before_value" not in decision or not _review_value_equal(value, decision["before_value"]) or not _review_value_equal(getattr(teacher, field), value):
                        raise TeacherSyncError(f"Reviewed retained field changed: {teacher_id}.{field}")
                    # The raw candidates and observations remain in the input;
                    # retaining a field does not certify their current accuracy.
                    retained_fields.add(field)
                    continue
                if decision.get("clear") is True and source.compiled_database_identity is not None:
                    if "before_value" not in decision or not any(_review_value_equal(getattr(teacher, field), reviewed) for reviewed in (decision["before_value"], value)):
                        raise TeacherSyncError(f"Reviewed clear field changed: {teacher_id}.{field}")
                elif "before_value" in decision and not any(_review_value_equal(getattr(teacher, field), reviewed) for reviewed in (decision["before_value"], value)):
                    raise TeacherSyncError(f"Reviewed field changed from its before or approved after value: {teacher_id}.{field}")
                if field == "profile_url" and decision.get("target_binding_refs") and isinstance(value, str):
                    other_owners = set(identifiers.get(("profile_url", canonical_url(value)), [])) - {teacher_id}
                    if other_owners:
                        raise TeacherSyncError("The reviewed profile URL belongs to another existing teacher.")
                is_clear = decision.get("clear") is True and value in ("", [], None)
                if not is_clear and (
                    not any(_review_value_equal(value, candidate) for candidate in candidates)
                    or candidate_sources[field, digest(value)].isdisjoint(decision["source_keys"])
                ):
                    raise TeacherSyncError(f"Field decision does not select a source value: {teacher_id}.{field}")
            elif len(candidates) > 1:
                # Different spellings of the same external ID URL are equivalent.
                kind = field.removesuffix("_url")
                same_external = kind in {"orcid", "scopus", "researcherid"} and len({_external_id(kind, v) for v in candidates}) == 1 and bool(_external_id(kind, candidates[0]))
                if field.endswith("_url") and (len({canonical_url(v) for v in candidates}) == 1 or same_external):
                    value = candidates[0]
                else:
                    field_conflicts.append({"teacher_id": teacher_id, "field": field, "values": candidates,
                                            "source_keys": sorted(record_keys)})
                    continue
            elif candidates:
                value = candidates[0]
            else:
                continue
            model_field = Teacher._meta.get_field(field)
            try:
                value = model_field.clean(value, teacher)
            except ValidationError as error:
                raise TeacherSyncError(f"Invalid value for {teacher_id}.{field}: {error.messages}") from error
            old = getattr(teacher, field)
            if old != value:
                before[field], after[field] = old, value
        # A validated hold proposes no profile write. Resolve only that write
        # conflict after target/source-key/exact-before checks; shared URLs stay
        # excluded from identity matching and from new-value candidates above.
        field_conflicts.extend(issue for issue in shared_profile_conflicts
                               if issue["field"] not in retained_fields)
        if after:
            # Identity reuse evidence is not approval for a profile clear/choice.
            # Preserve it, then record the complete decision for actual writes
            # only. Holds/no-op decisions belong to the sealed source, not a
            # change ledger claiming those fields were written.
            evidence = [{"source_key": r.source_key, **e} for r, e in source_records]
            evidence.extend({"kind": "reviewed_field_decision", "method": "reviewed_field_decision", "field": field,
                             "decision": deepcopy(decisions[field])} for field in sorted(after) if field in decisions)
            changes.append({"teacher_id": teacher_id, "before": before, "after": after,
                            "evidence": evidence})
    resolved_records = {record.source_key: teacher_id for teacher_id, rows in matched.items() for record, _ in rows}
    lifecycle_pending, lifecycle_claims, lifecycle_reviewed = [], 0, 0
    source_validation_issues = []
    for record in source.records:
        issues = record.observation.get("validation_issues", [])
        if issues:
            source_validation_issues.append({
                "source_key": record.source_key, "raw_digest": record.raw_digest,
                "file": record.file, "row": record.row, "name": record.name,
                "issues": issues,
            })
        for axis, claim in record.observation.get("lifecycle", {}).items():
            if axis == "version":
                continue
            lifecycle_claims += 1
            if claim["status"] == "reviewed_evidence":
                lifecycle_reviewed += 1
            else:
                lifecycle_pending.append({"source_key": record.source_key, "raw_digest": record.raw_digest,
                                          "file": record.file, "row": record.row, "name": record.name,
                                          "department": record.department, "teacher_id": resolved_records.get(record.source_key),
                                          "axis": axis, **claim})
    # A reviewed alias may intentionally differ from the target's old mailbox.
    # Preserve even currently absent source owners: otherwise a third person can
    # acquire that identifier after preview without changing matched_kinds or
    # the target's own guards. This is identity state, not user rating state.
    source_identifier_state = [
        {"kind": kind, "value": value, "teacher_ids": sorted(identifiers.get((kind, value), []))}
        for kind, value in sorted({(kind, value) for record in source.records
                                   for kind, value in record.identifiers.items() if value})
    ]
    payload = {"changes": changes, "bindings": [binding_plans[key] for key in sorted(binding_plans)],
               "observations": sorted(observation_creates, key=lambda o: (o["relation_key"], o["context_digest"], o["observation_digest"])),
               "identity_state": identity_state, "deferred": deferred, "field_conflicts": field_conflicts,
               "source_identifier_state": source_identifier_state,
               "source_identifier_collisions": list(source_identifier_collisions.values()),
               "source_validation_issues": source_validation_issues,
               "lifecycle_pending": lifecycle_pending,
               "coverage": "complete" if not deferred and not field_conflicts and not lifecycle_pending else "partial",
               "counts": {"source_records": len(source.records), "matched_source_records": sum(map(len, matched.values())),
                          "matched_teachers": len(matched), "teacher_updated": len(changes),
                          "fields_updated": sum(len(c["after"]) for c in changes),
                          "bindings_created": len(binding_plans), "observations_created": len(observation_creates),
                          "deferred_records": len(deferred), "field_conflicts": len(field_conflicts),
                          "source_identifier_collisions": len(source_identifier_collisions),
                          "source_validation_issue_records": len(source_validation_issues),
                          "source_validation_issues": sum(len(item["issues"]) for item in source_validation_issues),
                          "lifecycle_claims": lifecycle_claims, "lifecycle_reviewed_evidence": lifecycle_reviewed,
                          "lifecycle_pending_claims": len(lifecycle_pending),
                          "teacher_created": 0, "teacher_deleted": 0, "teacher_merged": 0}}
    # The historical identity-only workflows already pin their relevant owners.
    # An unrelated appointment for the same owner must not invalidate that review.
    if binding_rows and not (legacy_targets or course_targets):
        payload["prior_evidence_sha256"] = prior_evidence_digest(
            binding_rows, ((str(pk), checksum, sha) for (pk, checksum), sha in observations.items()))
        updated = {item["teacher_id"] for item in changes}
        payload["reused_observations"] = [
            {"teacher_id": pk, "relation_key": relation, "context_digest": context, "observation_digest": checksum}
            for pk, relation, context, checksum in sorted(reused) if pk in updated
        ]
    if legacy_targets:
        if changes:
            raise TeacherSyncError("Historical seed binding-only batch cannot contain any Teacher profile updates.")
        payload["review_legacy_seed_state"] = legacy_state
    if course_targets:
        if changes:
            raise TeacherSyncError("Historical course binding-only batch cannot contain any Teacher profile updates.")
        payload["review_legacy_course_state"] = course_state
    if reviewed_binding_state:
        payload["review_target_binding_state"] = reviewed_binding_state
    return seal_plan("teachers", database, source.metadata(), payload)


def synchronize_teachers(source: TeacherSource, *, database: str = "default", reviewed_plan: dict[str, Any] | None = None) -> dict[str, Any]:
    if reviewed_plan is None:
        return {"mode": "dry-run", "plan": build_teacher_plan(source, database=database)}
    with catalog_transaction(database, protect_teacher_identity=True):
        lock_ids = sorted(reviewed_plan.get("payload", {}).get("identity_state", {}))
        queryset = Teacher.objects.using(database).filter(pk__in=lock_ids).order_by("pk")
        queryset = queryset.select_for_update(no_key=True, nowait=True) if connections[database].vendor == "postgresql" else queryset.select_for_update()
        locked_teachers = {str(teacher.pk): teacher for teacher in queryset}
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
        commit_cache(run, invalidate_teacher_directory, database)
    run.refresh_from_db(using=database)
    return {"mode": "apply", "run_id": str(run.pk), "postprocess_status": run.postprocess_status,
            "postprocess_error": run.postprocess_error, "plan": current}


def write_teacher_plan(plan, locked_teachers, binding_ids, database):
    """Persist a verified plan within the caller's catalog transaction."""
    run = begin_run(plan["kind"], plan, database)
    payload = plan["payload"]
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
    return run
