"""Portable teacher release v1. Only approved final values cross the deployment boundary."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from django.core.exceptions import ValidationError

from core.catalog_sync import content_hash
from teachers.models import Teacher
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, name_tokens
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
        elif row["origin"] != "directory":
            raise TeacherSyncError("Unsupported teacher origin")
        for field in fields:
            _validate_change(row, field)
        if not row["bindings"]:
            raise TeacherSyncError("Teacher has no approved source context")
        for entry in row["bindings"]:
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


def write_private(path, data):
    encoded = (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(encoded)
    return hashlib.sha256(encoded).hexdigest()


def write_release(data, output):
    validate_release(data)
    return write_private(output, {**data, "content_sha256": content_hash(data)})
