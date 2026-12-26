"""Validate a portable catalog and resolve reviewed identities on the target database."""

from __future__ import annotations

import re
from collections import defaultdict
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email

from core.catalog_sync import content_hash
from core.models import CatalogSyncChange, CatalogSyncRun
from courses.models import Course
from teachers.models import Teacher, TeacherSourceBinding
from teachers.services.teacher_source import name_tokens

SCHEMA = "course-update-v1"
HISTORY_SCHEMA = "course-update-v2"
HISTORY_KIND = "course_history"
HISTORY_FIELDS = {"department", "offering_department", "teaching_type", "course_category"}
IDENTITY = ("name", "email", "department")
PROFILE = ("title", "profile_url")
SHA256 = re.compile(r"[a-f0-9]{64}")


class CourseSyncError(Exception):
    """A course synchronization cannot be completed safely."""


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise CourseSyncError("Duplicate JSON property in course source.")
    return obj


def _require(condition, message):
    if not condition:
        raise CourseSyncError(message)


def _number(value, *, minimum=0):
    return type(value) is int and value >= minimum


def _text(value):
    return isinstance(value, str) and value and value.strip() == value and "\0" not in value


def _validate_teacher(key, row):
    fields = {"kind", "labels", *IDENTITY}
    kind = row["kind"]
    if kind == "existing":
        if "anchor_subject" in row:
            fields.update(("anchor_subject", "owners_sha256"))
            _require(SHA256.fullmatch(row["owners_sha256"]), f"Invalid owner digest for {key}.")
            _require(_text(row["anchor_subject"]), f"Invalid course anchor for {key}.")
    elif kind == "directory":
        if "namesakes_sha256" in row:
            fields.add("namesakes_sha256")
            _require(
                SHA256.fullmatch(row["namesakes_sha256"]), f"Invalid namesake guard for {key}."
            )
        fields.add("directory_url")
        fields.update(set(PROFILE).intersection(row))
    else:
        _require(kind == "roster" and row["email"] == "", f"Invalid roster teacher {key}.")
    _require(set(row) == fields, f"Unexpected or missing teacher fields for {key}.")
    identity = [row[field] for field in IDENTITY]
    _require(content_hash(identity)[:16] == key, f"Teacher identity mismatch for {key}.")
    labels = row["labels"]
    _require(
        isinstance(labels, list)
        and labels
        and all(map(_text, labels))
        and len(set(labels)) == len(labels),
        f"Missing source labels for {key}.",
    )
    for field in (*IDENTITY, *PROFILE):
        if field not in row or (field == "email" and row[field] == ""):
            continue
        value = row[field]
        _require(
            _text(value) and len(value) <= Teacher._meta.get_field(field).max_length,
            f"Invalid {field} for teacher {key}.",
        )
    if kind == "directory":
        if row["email"]:
            validate_email(row["email"])
        for field in ("directory_url", "profile_url"):
            if field in row:
                URLValidator(schemes=["https"])(row[field])
                url = urlsplit(row[field])
                publication = (
                    field == "directory_url"
                    and url.netloc == "research.polyu.edu.hk"
                    and url.path.startswith("/en/publications/")
                )
                _require(url.netloc == "www.polyu.edu.hk" or publication, f"Invalid directory host for {key}.")


def _validate_term(term, section, teachers, metadata_fields, history_codes):
    fields = {"raw_records", "unchanged_records", "subjects", "deferred"}
    routed = section.get("history_variants", {})
    if history_codes and routed:
        fields.add("history_variants")
    _require(
        re.fullmatch(r"\d{4}[123]", term)
        and set(section) == fields and isinstance(routed, dict),
        f"Invalid term section {term}.",
    )
    count = section["unchanged_records"]
    _require(
        _number(count)
        and _number(section["raw_records"], minimum=1)
        and isinstance(section["subjects"], list)
        and section["subjects"]
        and isinstance(section["deferred"], list),
        f"Invalid inventory for {term}.",
    )
    codes, used = set(), set()
    for subject in section["subjects"]:
        _require(
            set(subject) == {"metadata", "teacher_sets", "variants"}
            and _number(subject["variants"], minimum=1),
            f"Invalid subject in {term}.",
        )
        count += subject["variants"]
        meta = subject["metadata"]
        code = meta["subject_code"]
        _require(
            set(meta) == metadata_fields
            and _text(code)
            and code == code.upper()
            and _text(meta["title"])
            and code not in codes,
            f"Invalid or repeated subject {code}.",
        )
        codes.add(code)
        for field, value in meta.items():
            _require(
                isinstance(value, str)
                and "\0" not in value
                and len(value) <= Course._meta.get_field(field).max_length,
                f"Invalid {field} in {code}.",
            )
        _require(meta["level"] in Course.Level.values, f"Invalid level for {code}.")
        groups = subject["teacher_sets"]
        _require(isinstance(groups, list) and groups, f"Missing teacher sets in {code}.")
        seen = set()
        for group in groups:
            _require(
                isinstance(group, list)
                and len(set(group)) == len(group)
                and all(key in teachers for key in group)
                and (group or len(groups) == 1)
                and frozenset(group) not in seen,
                f"Invalid or duplicate teacher set in {code}.",
            )
            used.update(group)
            seen.add(frozenset(group))
    deferred = set()
    for code, variants in routed.items():
        _require(
            code in history_codes and _number(variants) and (variants == 0) == (code in codes),
            f"Invalid historical subject in {term}.",
        )
        count += variants
    for item in section["deferred"]:
        code = item["subject_code"]
        _require(
            set(item) == {"subject_code", "variants", "reasons"}
            and _text(code)
            and code not in deferred
            and code not in routed
            and _number(item["variants"])
            and (item["variants"] == 0) == (code in codes)
            and isinstance(item["reasons"], list)
            and item["reasons"]
            and all(map(_text, item["reasons"])),
            f"Invalid deferred subject in {term}.",
        )
        deferred.add(code)
        count += item["variants"]
    _require(count == section["raw_records"], f"Variant count mismatch in {term}.")
    return used


def _validate_history(changes, teachers):
    """A correction covers a complete prior course, including all its offerings."""
    _require(isinstance(changes, list) and changes, "Missing historical corrections.")
    seen, targets, additions = set(), set(), set()
    for row in changes:
        code = row["subject_code"]
        evidence, before, after = row["evidence"], row["before"], row["after"]
        error = f"Invalid history for {code}."
        _require(
            set(row) == {"subject_code", "title", "initial_term", "reason", "evidence", "before", "after", "catalog"}
            and _text(code) and code == code.upper() and _text(row["title"])
            and len(code) <= Course._meta.get_field("subject_code").max_length
            and row["reason"] in {"unlisted", "role", "split", "assignment"}
            and isinstance(evidence, dict) and row["initial_term"] in evidence
            and isinstance(before, list) and before and isinstance(after, list)
            and isinstance(row["catalog"], dict) and row["catalog"].keys() <= HISTORY_FIELDS,
            error,
        )
        for term, source in evidence.items():
            _require(
                re.fullmatch(r"\d{4}[123]", term) and set(source) == {"seed_index", "staff"}
                and _number(source["seed_index"]) and isinstance(source["staff"], list)
                and all(map(_text, source["staff"])), error,
            )
        for field, change in row["catalog"].items():
            _require(
                isinstance(change, list) and len(change) == 2 and isinstance(change[0], str)
                and _text(change[1]) and change[0] != change[1]
                and len(change[1]) <= Course._meta.get_field(field).max_length, error,
            )
        _require(all(isinstance(t, list) and len(t) == 3 and _text(t[0])
                     and all(isinstance(v, str) for v in t) for t in before), error)
        original = {content_hash(t)[:16] for t in before}
        replacement = set(after)
        _require(
            len(original) == len(before) and len(replacement) == len(after)
            and original != replacement and replacement - original <= teachers.keys(), error,
        )
        if row["reason"] == "unlisted":
            _require(len(before) == 1 and before[0][0] == "Unknown" and not after
                     and all(not s["staff"] for s in evidence.values()), error)
        else:
            _require(after and all(s["staff"] for s in evidence.values()), error)
            if row["reason"] == "role":
                _require(replacement < original, error)
        old_key, new_key = (code, frozenset(original)), (code, frozenset(replacement))
        _require(old_key not in seen and new_key not in targets, f"Duplicate history for {code}.")
        seen.add(old_key)
        targets.add(new_key)
        additions.update(replacement - original)
    _require(seen.isdisjoint(targets), "Chained history corrections are not allowed.")
    return additions


def validate_release(document, metadata_fields):
    """Validate the complete release, including the optional pre-term repair batch."""
    try:
        schema = document.get("schema")
        _require(schema in (SCHEMA, HISTORY_SCHEMA), "Unsupported course release schema.")
        fields = {"schema", "source", "content_sha256", "teachers", "terms"}
        if schema == HISTORY_SCHEMA:
            fields.add("history")
        _require(
            set(document) == fields
            and document["content_sha256"]
            == content_hash({k: v for k, v in document.items() if k != "content_sha256"}),
            "Course release contents changed.",
        )
        source = document["source"]
        digests = {
            "archive_sha256",
            "seed_sha256",
            "reference_raw_sha256",
            "raw_sha256",
            "merged_sha256",
        }
        _require(
            set(source) == digests | {"raw_records", "merged_records"},
            "Unexpected course inventory fields.",
        )
        for field in sorted(digests):
            _require(SHA256.fullmatch(source[field]), f"Invalid source digest: {field}.")
        teachers = document["teachers"]
        labels, identifiers, additions = {}, set(), set()
        for key, row in teachers.items():
            _validate_teacher(key, row)
            if row["kind"] != "existing":
                name = name_tokens(row["name"])
                _require(name and name not in additions, f"Repeated new teacher name for {key}.")
                additions.add(name)
            for label in row["labels"]:
                _require(
                    labels.setdefault(label.casefold(), key) == key, f"Conflicting label for {key}."
                )
            for field in ("email", "profile_url"):
                if row.get(field):
                    value = row[field].casefold().rstrip("/")
                    _require(value not in identifiers, f"Duplicate {field} for {key}.")
                    identifiers.add(value)
        terms = document["terms"]
        _require(isinstance(terms, dict) and terms, "Missing release terms.")
        used = _validate_history(document["history"], teachers) if schema == HISTORY_SCHEMA else set()
        for term, part in terms.items():
            history_codes = {
                r["subject_code"] for r in document.get("history", []) if term in r["evidence"]
            }
            used.update(_validate_term(term, part, teachers, metadata_fields, history_codes))
        _require(used == set(teachers), "Unreferenced release teachers.")
        _require(
            _number(source["raw_records"])
            and _number(source["merged_records"])
            and sum(part["raw_records"] for part in terms.values()) <= source["raw_records"]
            and sum(len(part["subjects"]) for part in terms.values()) <= source["merged_records"],
            "Course release exceeds the source inventory.",
        )
    except (KeyError, TypeError, AttributeError, ValueError, ValidationError) as exc:
        raise CourseSyncError(f"Malformed course release: {exc}") from exc


def read_term(document, term, expected_records, metadata_fields):
    validate_release(document, metadata_fields)
    _require(term in document["terms"], f"Term {term} is not in the course release.")
    section = document["terms"][term]
    _require(expected_records == section["raw_records"], f"Term {term} record count mismatch.")
    return section, document["teachers"]


def history_receipt(sha256, database):
    return CatalogSyncRun.objects.using(database).filter(
        kind=HISTORY_KIND, status="applied", plan__source__sha256=sha256,
    ).first()


def _identifiers(email, profile_url):
    if email:
        yield "email:" + email.strip().casefold()
    if profile_url:
        yield profile_url.casefold().rstrip("/")


def resolve_teachers(teachers, database):
    """Only a reviewed creation may create. Reuse across terms requires its creation receipt."""
    directory = {}
    by_identity, by_name, owners = defaultdict(list), defaultdict(set), defaultdict(set)
    for teacher in Teacher.objects.using(database).only(*IDENTITY, "profile_url"):
        directory[teacher.pk] = teacher
        by_identity[teacher.name, teacher.email, teacher.department].append(teacher)
        by_name[name_tokens(teacher.name)].add(teacher.pk)
        for identifier in _identifiers(teacher.email, teacher.profile_url):
            owners[identifier].add(teacher.pk)
    bindings = TeacherSourceBinding.objects.using(database).values_list(
        "relation_key", "teacher_id"
    )
    for relation, teacher_id in bindings:
        owners[relation.casefold().rstrip("/")].add(teacher_id)

    receipts = (
        CatalogSyncChange.objects.using(database)
        .filter(
            run__kind__in=("courses", HISTORY_KIND),
            run__status="applied",
            model_label="teachers.teacher",
            before={},
        )
        .values_list("evidence__course_teacher", "object_id")
    )
    created = {}
    for key, pk in receipts:
        if key in teachers:
            _require(key not in created, f"Duplicate teacher creation receipt for {key}.")
            created[key] = pk
    targets = {}
    for key, row in teachers.items():
        matches = by_identity[tuple(row[field] for field in IDENTITY)]
        claims = set()
        for identifier in _identifiers(row["email"], row.get("profile_url")):
            claims.update(owners[identifier])
        anchor = row.get("anchor_subject")
        if anchor:
            # Known duplicate personnel files may share both email and profile.
            # Pin every candidate and require one historical teaching link.
            candidates = claims.union(t.pk for t in matches)
            pool = sorted(
                [getattr(directory[pk], field) for field in (*IDENTITY, "profile_url")]
                for pk in candidates
            )
            _require(
                content_hash(pool) == row["owners_sha256"], f"Changed teacher owners for {key}."
            )
            linked = Teacher.objects.using(database).filter(
                pk__in=candidates, courses__subject_code=anchor
            )
            linked_ids = set(linked.values_list("pk", flat=True))
            _require(len(linked_ids) == 1, f"Ambiguous course anchor for {key}.")
            matches = [teacher for teacher in matches if teacher.pk in linked_ids]
        if row["kind"] == "existing":
            _require(
                len(matches) == 1, f"Expected one existing teacher for {key}, found {len(matches)}."
            )
        else:
            if key in created:
                _require(
                    len(matches) == 1 and str(matches[0].pk) == created[key],
                    f"Previously created teacher changed for {key}.",
                )
            else:
                _require(not matches, f"Unreviewed existing teacher for {key}.")
            candidates = by_name[name_tokens(row["name"])] - {t.pk for t in matches}
            namesakes = sorted([getattr(directory[pk], f) for f in IDENTITY] for pk in candidates)
            _require(
                not any(dept.casefold() == row["department"].casefold() for _, _, dept in namesakes)
                and (content_hash(namesakes) if namesakes else None) == row.get("namesakes_sha256"),
                f"Unreviewed namesake for {key}.",
            )
        if not anchor:
            _require(
                claims.issubset(t.pk for t in matches),
                f"Identifier already belongs to another teacher for {key}.",
            )
        targets[key] = matches[0] if matches else None
    return targets
