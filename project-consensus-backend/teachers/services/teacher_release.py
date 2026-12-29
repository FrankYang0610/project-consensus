"""Portable teacher release v1. Only approved final values cross the deployment boundary."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from django.core.exceptions import ValidationError

from core.catalog_sync import content_hash, write_private
from core.models import CatalogSyncChange
from teachers.models import Teacher
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, name_tokens, personal_profile_identifier
from teachers.services.teacher_sync import _teacher_identifiers

SCHEMA = "teacher-update-v1"
CONTEXT = ("name", "email", "department")
OWNED = frozenset((*PROFILE_FIELDS, "department"))
SHA = re.compile(r"[0-9a-f]{64}")


def context(teacher):
    return {field: getattr(teacher, field) for field in CONTEXT}


def owner_key(teacher):
    """An archived UUID is meaningful only on the machine that produced it."""
    return content_hash([context(teacher), _teacher_identifiers(teacher)])


def catalog_guard(teacher):
    return content_hash({field: getattr(teacher, field) for field in (*CONTEXT, *PROFILE_FIELDS)})


def verify_directory_creations(rows, database):
    """A course-created directory stub needs its own original receipt, never a timetable label."""
    pending = {pk: row for pk, row in rows.items() if row["origin"] == "course_directory"}
    if not pending:
        return
    creations = CatalogSyncChange.objects.using(database).filter(
        model_label="teachers.teacher", object_id__in=pending, before={},
        run__kind__in=("courses", "course_history"), run__status="applied",
    ).values_list("object_id", "run__plan__source__sha256", "after", "evidence", "compensated_fields")
    for pk, sha, after, evidence, compensated in creations:
        row = pending.pop(pk, None)
        source = evidence.get("source", {})
        if (not row or compensated or not sha or source.get("kind") != "directory"
                or after != row["identity"] or any(source.get(k) != after[k] for k in CONTEXT)):
            raise TeacherSyncError(f"Invalid course directory creation for {pk}")
        receipt = content_hash([sha, after, evidence])
        obs = row["bindings"][0]["observations"][0]
        if (obs["source_url"] != source.get("directory_url")
                or obs["refresh_provenance"]["course_creation_sha256"] != receipt):
            raise TeacherSyncError(f"Course directory receipt changed for {pk}")
    if pending:
        raise TeacherSyncError("Missing course directory creation receipt")


def _validate_directory_profile(row, owners):
    # Only an approved first personal page may fill a blank directory stub.
    profile = row["after"].get("profile_url", "")
    if (row["identity"]["email"] or any(row["before"].values())
            or not set(row["after"]) <= {"title", "avatar_url", "profile_url"}
            or not personal_profile_identifier(profile) or not profile.startswith("https://")
            or not SHA.fullmatch(row["catalog_guard"]) or len(row["bindings"]) != 1):
        raise TeacherSyncError("Invalid course directory profile")
    entry, = row["bindings"]
    evidence = entry["evidence"]
    personal_url = personal_profile_identifier(profile)
    if (evidence.get("method") != "reviewed" or evidence["identifiers"].get("profile_url") != personal_url
            or len(entry["observations"]) != 1 or owners.get(content_hash(["profile_url", personal_url])) != []):
        raise TeacherSyncError("Missing reviewed personal page")
    obs, = entry["observations"]
    proof = obs.get("refresh_provenance", {})
    if (obs.get("profile_url") != profile or not obs.get("source_url")
            or any(obs.get(k) != row["identity"][k] for k in ("name", "department"))
            or not all(SHA.fullmatch(proof.get(k, "")) for k in (
                "course_creation_sha256", "previous_record_sha256", "record_sha256", "detail_sha256"))):
        raise TeacherSyncError("Incomplete course directory evidence")


def owner_index(teachers, watched):
    """Include unbound people and identifiers with no current owner in the comparison."""
    owners = {key: [] for key in watched}
    for teacher in teachers:
        identifiers = _teacher_identifiers(teacher)
        identifiers["name"] = name_tokens(teacher.name)
        keys = {content_hash([kind, value]) for kind, value in identifiers.items() if value}
        for key in keys.intersection(owners):
            owners[key].append(owner_key(teacher))
    return {key: sorted(values) for key, values in owners.items()}


def cleared_fields(changes):
    return sorted(k for k, v in changes.items() if v in ("", None, []))


def _validate_change(row, field):
    old, new = row["before"][field], row["after"][field]
    if old == new or (field == "department" and not str(new or "").strip()):
        raise TeacherSyncError(f"Invalid change to {field}")
    for value in (old, new):
        if field in {"tags", "languages"}:
            valid = isinstance(value, list) and all(isinstance(x, str) for x in value)
        elif field == "years_experience":
            valid = value is None or type(value) is int
        else:
            valid = isinstance(value, str)
        if not valid:
            raise TeacherSyncError(f"Invalid type for {field}")
    try:
        Teacher._meta.get_field(field).clean(new, None)
    except ValidationError as exc:
        raise TeacherSyncError(f"Invalid approved value for {field}: {exc.messages}") from exc


def validate_release(data):
    if data["schema"] != SCHEMA or not isinstance(data["release"], str) or not data["release"].strip() or not data["teachers"]:
        raise TeacherSyncError("Expected a non-empty teacher-update-v1 release")
    if not isinstance(data["namespace"], str) or not 0 < len(data["namespace"]) <= 64:
        raise TeacherSyncError("Invalid source namespace")
    if not data["source_inventories"] or not all(SHA.fullmatch(h) for h in data["source_inventories"]):
        raise TeacherSyncError("Missing source inventory hashes")
    owners = data["owners"]
    if not owners or not all(SHA.fullmatch(k) and isinstance(v, list) and all(SHA.fullmatch(t) for t in v)
                             for k, v in owners.items()):
        raise TeacherSyncError("Invalid identifier owners")
    targets, bindings = set(), set()
    for row in data["teachers"]:
        identity = row["identity"]
        if (set(identity) != set(CONTEXT) or not all(isinstance(x, str) for x in identity.values())
                or not identity["name"].strip() or not SHA.fullmatch(row["key"]) or row["key"] in targets):
            raise TeacherSyncError("Invalid or repeated teacher identity")
        targets.add(row["key"])
        fields = set(row["after"])
        if fields != set(row["before"]) or not fields <= OWNED:
            raise TeacherSyncError("Mismatched or protected teacher fields")
        if row.get("clears", []) != cleared_fields(row["after"]):
            raise TeacherSyncError("Every cleared field must be explicitly approved")
        if "department" in fields and row["before"]["department"] != identity["department"]:
            raise TeacherSyncError("Department does not match the initial identity")
        if row["origin"] in ("legacy_seed", "legacy_course"):
            if fields or not SHA.fullmatch(row["catalog_guard"]):
                raise TeacherSyncError("Historical identity-only targets cannot change profiles")
        elif row["origin"] == "course_directory":
            _validate_directory_profile(row, owners)
        elif row["origin"] != "directory":
            raise TeacherSyncError("Unsupported teacher origin")
        for field in fields:
            _validate_change(row, field)
        if not row["bindings"]:
            raise TeacherSyncError("Teacher has no approved source context")
        for entry in row["bindings"]:
            if type(entry.get("requires_existing", False)) is not bool:
                raise TeacherSyncError("Invalid source binding requirement")
            key = entry["relation_key"], entry["context_digest"]
            if (not isinstance(key[0], str) or not 0 < len(key[0]) <= 2048 or not SHA.fullmatch(key[1])
                    or key in bindings or not isinstance(entry["evidence"], dict) or not entry["evidence"]
                    or not isinstance(entry["evidence"]["source_name"], str)
                    or not isinstance(entry["observations"], list) or not entry["observations"]
                    or not all(isinstance(obs, dict) and obs for obs in entry["observations"])):
                raise TeacherSyncError("Invalid or duplicated source binding")
            for collision in entry["evidence"].get("reviewed_source_identifier_collisions", []):
                if not all(SHA.fullmatch(k) for k in collision["owner_keys"]):
                    raise TeacherSyncError("Invalid reviewed identifier collision")
            bindings.add(key)
            digests = [content_hash(obs) for obs in entry["observations"]]
            if len(set(digests)) != len(digests):
                raise TeacherSyncError("Repeated appointment observation")
            required = entry.get("required_observations", [])
            if (not isinstance(required, list) or required != sorted(set(required))
                    or not set(required) <= set(digests) or (required and not entry.get("requires_existing"))):
                raise TeacherSyncError("Invalid existing appointment requirement")


def _unique_object(pairs):
    result = dict(pairs)
    if len(pairs) != len(result):
        raise TeacherSyncError("Duplicate JSON property in teacher release")
    return result


def read_release(path, expected_sha256=None):
    raw = Path(path).read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and expected_sha256 != sha:
        raise TeacherSyncError("Teacher release SHA-256 mismatch")
    data = json.loads(raw, object_pairs_hook=_unique_object)
    try:
        if data.pop("content_sha256") != content_hash(data):
            raise TeacherSyncError("Teacher release contents changed")
        validate_release(data)
    except (KeyError, TypeError, AttributeError) as exc:
        raise TeacherSyncError(f"Malformed teacher release: {exc}") from exc
    return data, sha


def write_release(data, output):
    validate_release(data)
    return write_private(output, {**data, "content_sha256": content_hash(data)})
