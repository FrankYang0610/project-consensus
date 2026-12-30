from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from django.core.cache import cache
from django.db import connections
from django.db.models.functions import Trim, Upper
from django.utils import timezone

from core.catalog_sync import (
    assert_reviewed_plan,
    begin_run,
    catalog_transaction,
    commit_cache,
    content_hash,
    ensure_catalog_ready,
    finalize_run,
    report_postprocess_failure,
    seal_plan,
)
from core.models import CatalogSyncChange
from courses.models import Course
from courses.services.course_release import (
    PROFILE,
    CourseSyncError,
    history_receipt,
    read_term,
    resolve_teachers,
    term_receipt,
    unique_object,
    verify_offerings,
)
from courses.services.course_stats import COURSE_STATS_CACHE_KEY
from teachers.models import Teacher
from teachers.services.teachers_stats import invalidate_teacher_directory


COURSE_SYNC_ADVISORY_LOCK_ID = 0x434F555253455359
SEMESTER_ORDER = {"spring": 1, "summer": 2, "fall": 3}


METADATA_FIELDS = (
    "title",
    "department",
    "offering_department",
    "level",
    "credits",
    "teaching_type",
    "selection_category",
    "course_category",
)
CATALOG_UPDATE_FIELDS = (*METADATA_FIELDS, "terms")


@dataclass(frozen=True)
class AcademicTerm:
    source: str
    year: int
    semester: str

    def as_dict(self) -> dict[str, int | str]:
        return {"year": self.year, "semester": self.semester}


@dataclass(frozen=True)
class CourseMetadata:
    subject_code: str
    title: str
    department: str
    offering_department: str
    level: str
    credits: str
    teaching_type: str
    selection_category: str
    course_category: str

    def update_values(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in METADATA_FIELDS}

    def creation_values(self, term: AcademicTerm) -> dict[str, Any]:
        return {
            "subject_code": self.subject_code,
            **self.update_values(),
            "terms": [term.as_dict()],
            "term_year": term.year,
            "term_semester": term.semester,
        }


@dataclass(frozen=True)
class SourceBundle:
    path: Path
    sha256: str
    term: AcademicTerm
    source_records: int
    selected_records: int
    subjects: list[dict]
    teachers: dict[str, dict]
    unchanged_records: int
    deferred: list[dict]
    requires_history: bool
    history_variants: dict[str, int]


@dataclass
class PlannedTeacher:
    key: str
    name: str
    department: str
    profile: dict[str, str]
    teacher_id: str | None = None


@dataclass
class CourseOperation:
    status: str
    identity: str
    metadata: CourseMetadata
    teacher_keys: tuple[str, ...]
    changes: dict[str, dict[str, Any]]
    course_id: str | None = None
    course: Course | None = field(default=None, repr=False)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "identity": self.identity,
            "course_id": self.course_id,
            "subject_code": self.metadata.subject_code,
            "teacher_keys": list(self.teacher_keys),
            "changes": self.changes,
        }


@dataclass
class SyncPlan:
    source: SourceBundle
    teacher_decisions: list[dict]
    planned_teachers: list[PlannedTeacher]
    operations: list[CourseOperation]
    applied: bool = False
    catalog_state: str = ""
    reviewed: dict = field(default_factory=dict, repr=False)
    run_id: str | None = None
    verified_run: str | None = None

    @property
    def counts(self) -> dict[str, int]:
        statuses = Counter(op.status for op in self.operations)
        return {
            # Preserve the existing JSON and ledger schema for reviewed releases.
            "teacher_exact": len(self.teacher_decisions) - len(self.planned_teachers),
            "teacher_fuzzy": 0,
            "teacher_reused_planned": 0,
            "teacher_created": len(self.planned_teachers),
            "teacher_ambiguous": 0,
            "course_created": statuses["create"],
            "course_updated": statuses["update"],
            "course_unchanged": statuses["unchanged"],
            "collisions": 0,
            "protected_field_changes": 0,
            "errors": 0,
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": "apply" if self.applied else "dry-run",
            "run_id": self.run_id,
            "verified_run": self.verified_run,
            "fingerprint": self.reviewed.get("fingerprint"),
            "deferred": list(self.source.deferred),
            "history_variants": self.source.history_variants,
            "source": {
                "path": str(self.source.path),
                "sha256": self.source.sha256,
                "source_records": self.source.source_records,
                "selected_records": self.source.selected_records,
                "unique_records": len(self.source.subjects),
                "duplicate_records": 0,
                "unchanged_records": self.source.unchanged_records,
            },
            "term": {
                "source": self.source.term.source,
                "year": self.source.term.year,
                "semester": self.source.term.semester,
            },
            "counts": self.counts,
            "teacher_decisions": [row.copy() for row in self.teacher_decisions],
            "teachers_to_create": [asdict(teacher) for teacher in self.planned_teachers],
            "courses": [operation.as_dict() for operation in self.operations],
            "protected_field_changes": [],
            "collisions": [],
            "errors": [],
        }


def parse_academic_term(raw_term: str) -> AcademicTerm:
    term = str(raw_term or "").strip()
    if not re.fullmatch(r"\d{4}[123]", term):
        raise CourseSyncError(
            f"Invalid term {raw_term!r}; expected YYYY1, YYYY2, or YYYY3."
        )
    base_year = int(term[:4])
    semester_code = term[-1]
    if semester_code == "1":
        return AcademicTerm(term, base_year, "fall")
    if semester_code == "2":
        return AcademicTerm(term, base_year + 1, "spring")
    return AcademicTerm(term, base_year + 1, "summer")


def read_course_file(source_path: Path, expected_sha256: str):
    path = Path(source_path).expanduser().resolve()
    expected_hash = str(expected_sha256 or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
        raise CourseSyncError("Expected SHA-256 must be 64 hexadecimal characters.")
    if not path.is_file():
        raise CourseSyncError(f"Course source file does not exist: {path}")

    try:
        source_bytes = path.read_bytes()
    except OSError as error:
        raise CourseSyncError(f"Unable to read course source: {error}") from error
    if source_bytes.startswith(b"version https://git-lfs.github.com/spec/v1"):
        raise CourseSyncError(
            f"Course source is a Git LFS pointer, not materialized JSON: {path}"
        )
    actual_hash = hashlib.sha256(source_bytes).hexdigest()
    if actual_hash != expected_hash:
        raise CourseSyncError(
            f"Course source SHA-256 mismatch: expected {expected_hash}, got {actual_hash}."
        )

    try:
        payload = json.loads(source_bytes, object_pairs_hook=unique_object)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise CourseSyncError(f"Unable to parse course source JSON: {error}") from error
    return path, actual_hash, payload


def load_course_source(
    source_path: Path,
    term: str,
    expected_sha256: str,
    expected_records: int,
) -> SourceBundle:
    academic_term = parse_academic_term(term)
    if expected_records < 0:
        raise CourseSyncError("Expected record count cannot be negative.")
    path, actual_hash, payload = read_course_file(source_path, expected_sha256)
    if not isinstance(payload, dict):
        raise CourseSyncError("Expected a reviewed course release, not a crawler export.")
    section, teachers = read_term(payload, academic_term.source, expected_records, {f.name for f in fields(CourseMetadata)})
    return SourceBundle(
        path=path, sha256=actual_hash, term=academic_term,
        source_records=payload["source"]["raw_records"], selected_records=expected_records,
        subjects=section["subjects"], teachers=teachers, unchanged_records=section["unchanged_records"],
        deferred=section["deferred"], requires_history="history" in payload,
        history_variants=section.get("history_variants", {}),
    )


def _plan_teachers(source, database, replay):
    """Check every identity on import. A receipt verifies only its own term."""
    selected = sorted({key for row in source.subjects for group in row["teacher_sets"] for key in group})
    scope = {key: source.teachers[key] for key in selected} if replay else source.teachers
    targets = resolve_teachers(scope, database, replay=replay)
    keys, decisions, additions = {}, [], []
    for key in selected:
        row = source.teachers[key]
        teacher = targets[key]
        pk = str(teacher.pk) if teacher else None
        target = f"existing:{pk}" if teacher else f"new:{key}"
        keys[key] = target
        if not teacher:
            profile = {f: row[f] for f in ("email", *PROFILE) if f in row}
            additions.append(PlannedTeacher(target, row["name"], row["department"], profile))
        decisions.append({
            "raw_name": " | ".join(row["labels"]), "department": row["department"],
            "method": "exact" if teacher else "create", "score": None,
            "teacher_key": target, "teacher_id": pk, "teacher_name": row["name"],
            "ambiguous_teacher_ids": [],
        })
    if len(set(keys.values())) != len(keys):
        raise CourseSyncError("Multiple reviewed identities resolve to the same teacher.")
    return keys, decisions, additions


def _identity_label(subject_code: str, teacher_keys: tuple[str, ...]) -> str:
    teachers = ",".join(teacher_keys) if teacher_keys else "teacherless"
    return f"{subject_code}|{teachers}"


def _course_term_values(course: Course, term: AcademicTerm) -> tuple[list, bool]:
    """Keep the legacy scalar and term order. An older backfill owns no metadata."""
    if not isinstance(course.terms, list):
        raise CourseSyncError(f"Invalid terms for {course.pk}.")
    original = {"year": course.term_year, "semester": course.term_semester}
    terms = list(course.terms) or [original]
    seen = set()
    for item in terms:
        if (
            not isinstance(item, dict)
            or type(item.get("year")) is not int
            or item.get("semester") not in Course.Semester.values
        ):
            raise CourseSyncError(f"Invalid term for {course.pk}.")
        pair = (item["year"], SEMESTER_ORDER[item["semester"]])
        if pair in seen:
            raise CourseSyncError(f"Duplicate term for {course.pk}.")
        seen.add(pair)
    current = (term.year, SEMESTER_ORDER[term.semester])
    if current not in seen:
        terms.append(term.as_dict())
    if course.term_semester not in Course.Semester.values:
        raise CourseSyncError(f"Invalid original semester for {course.pk}.")
    latest = max(max(seen), (course.term_year, SEMESTER_ORDER[course.term_semester]))
    return terms, current >= latest


def _existing_courses_by_identity(
    subject_codes: set[str],
    *,
    lock_courses: bool,
    database: str,
) -> dict[tuple[str, tuple[str, ...]], list[Course]]:
    if not subject_codes:
        return {}
    queryset = (
        Course.objects.using(database)
        .annotate(_sync_subject_code=Upper(Trim("subject_code")))
        .filter(_sync_subject_code__in=subject_codes)
        .order_by("course_id")
        .prefetch_related("teachers")
    )
    if lock_courses:
        queryset = queryset.select_for_update(no_key=True)
    courses_by_identity: dict[tuple[str, tuple[str, ...]], list[Course]] = {}
    for course in queryset:
        teacher_keys = tuple(
            sorted(f"existing:{teacher.pk}" for teacher in course.teachers.all())
        )
        key = (course.subject_code.strip().upper(), teacher_keys)
        courses_by_identity.setdefault(key, []).append(course)
    return courses_by_identity


def _created_course_changes(
    metadata: CourseMetadata,
    teacher_keys: tuple[str, ...],
    term: AcademicTerm,
) -> dict[str, dict[str, Any]]:
    values: dict[str, Any] = {
        **metadata.creation_values(term),
        "teachers": list(teacher_keys),
        "last_updated": "set-at-apply",
    }
    return {
        field_name: {"before": None, "after": value}
        for field_name, value in values.items()
    }


def _updated_course_changes(
    course: Course,
    metadata: CourseMetadata,
    term: AcademicTerm,
) -> dict[str, dict[str, Any]]:
    terms, current = _course_term_values(course, term)
    # A catalog row with no scheduled classes does not clear prior details.
    desired = {k: v for k, v in metadata.update_values().items() if v} if current else {}
    desired["terms"] = terms
    changes: dict[str, dict[str, Any]] = {}
    for field_name, after in desired.items():
        before = getattr(course, field_name)
        if before != after:
            changes[field_name] = {"before": before, "after": after}
    if changes:
        changes["last_updated"] = {
            "before": course.last_updated.isoformat(),
            "after": "set-at-apply",
        }
    return changes


def build_sync_plan(
    source: SourceBundle,
    *,
    lock_courses: bool = False,
    database: str = "default",
) -> SyncPlan:
    if source.requires_history:
        receipt = history_receipt(source.sha256, database)
        if not receipt or receipt.postprocess_status != "completed":
            raise CourseSyncError("Complete repair_course_history for this release before syncing terms.")
    replay = term_receipt(source, database)
    targets, decisions, additions = _plan_teachers(source, database, replay)
    # read_term already rejects duplicate subject codes and unordered teacher sets.
    # Group and class IDs never enter the database identity.
    offerings = []
    for subject in source.subjects:
        metadata = CourseMetadata(**subject["metadata"])
        for group in subject["teacher_sets"]:
            offerings.append((metadata, tuple(sorted(targets[key] for key in group))))

    existing_courses = _existing_courses_by_identity(
        {metadata.subject_code for metadata, _ in offerings},
        lock_courses=lock_courses,
        database=database,
    )
    for identity, matches in existing_courses.items():
        if len(matches) > 1:
            course_ids = ", ".join(str(course.pk) for course in matches)
            raise CourseSyncError(
                f"Multiple existing courses match {_identity_label(*identity)}: {course_ids}."
            )
    # Include competing teacher sets, even if a proposed insert misses them.
    # Exclude live review counts, ratings, and activity timestamps.
    catalog_state = content_hash(
        sorted(
            (
                str(course.pk),
                code,
                keys,
                course.term_year,
                course.term_semester,
                [getattr(course, f) for f in CATALOG_UPDATE_FIELDS],
            )
            for (code, keys), courses in existing_courses.items()
            for course in courses
        )
    )
    operations: list[CourseOperation] = []
    for metadata, teacher_keys in offerings:
        subject_code = metadata.subject_code
        matches = existing_courses.get((subject_code, teacher_keys), [])
        identity_label = _identity_label(subject_code, teacher_keys)
        if not matches:
            operations.append(
                CourseOperation(
                    status="create",
                    identity=identity_label,
                    metadata=metadata,
                    teacher_keys=teacher_keys,
                    changes=_created_course_changes(
                        metadata, teacher_keys, source.term
                    ),
                )
            )
            continue

        course = matches[0]
        changes = _updated_course_changes(course, metadata, source.term)
        operations.append(
            CourseOperation(
                status="update" if changes else "unchanged",
                identity=identity_label,
                metadata=metadata,
                teacher_keys=teacher_keys,
                changes=changes,
                course_id=str(course.pk),
                course=course,
            )
        )

    if replay:
        verify_offerings(replay, source, operations, database)
    return SyncPlan(
        source=source,
        verified_run=str(replay.pk) if replay else None,
        catalog_state=catalog_state,
        teacher_decisions=decisions,
        planned_teachers=additions,
        operations=operations,
    )


def _acquire_advisory_lock(database: str) -> None:
    connection = connections[database]
    if connection.vendor != "postgresql":
        raise CourseSyncError("Course synchronization requires PostgreSQL.")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_try_advisory_xact_lock(%s)",
            [COURSE_SYNC_ADVISORY_LOCK_ID],
        )
        acquired = cursor.fetchone()[0]
    if not acquired:
        raise CourseSyncError("Another course synchronization is already running.")


def _verify_apply_counts(counts, expected):
    for name, value in expected.items():
        if value < 0:
            raise CourseSyncError(f"Expected {name} count cannot be negative.")
        actual = counts[name]
        if actual != value:
            raise CourseSyncError(
                f"Apply count mismatch for {name}: expected {value}, got {actual}."
            )


def _seal(plan: SyncPlan, database: str) -> dict:
    report = plan.as_dict()
    source = report.pop("source")
    source.pop("path")
    source["term"] = plan.source.term.source
    # A user's review may advance last_updated. The catalog and M2M guard
    # already covers all fields owned by the import.
    courses = []
    for operation in report["courses"]:
        changes = {k: v for k, v in operation["changes"].items() if k != "last_updated"}
        courses.append({**operation, "changes": changes})
    return seal_plan(
        "courses",
        database,
        source,
        {
            "verified_run": plan.verified_run,
            "catalog_state": plan.catalog_state,
            "teachers": report["teacher_decisions"],
            "create_teachers": report["teachers_to_create"],
            "courses": courses,
            "counts": report["counts"],
        },
    )


def _apply_plan(plan: SyncPlan, run, database: str) -> None:
    teacher_ids = {row["teacher_key"]: row["teacher_id"] for row in plan.teacher_decisions}
    ledger = []
    new_teachers = []
    for item in plan.planned_teachers:
        values = {"name": item.name, "department": item.department, **item.profile}
        teacher = Teacher(**values)
        new_teachers.append(teacher)
        item.teacher_id = teacher_ids[item.key] = str(teacher.pk)
        key = item.key.removeprefix("new:")
        evidence = {"course_teacher": key, "source": plan.source.teachers[key]}
        ledger.append(
            CatalogSyncChange(
                run=run,
                model_label="teachers.teacher",
                object_id=item.teacher_id,
                after=values,
                evidence=evidence,
            )
        )
    Teacher.objects.using(database).bulk_create(new_teachers, batch_size=250)
    for decision in plan.teacher_decisions:
        decision["teacher_id"] = teacher_ids[decision["teacher_key"]]

    now = timezone.now()
    term = plan.source.term
    courses, links = [], []
    updates = defaultdict(list)
    through = Course.teachers.through
    for op in plan.operations:
        if op.status == "unchanged":
            continue
        if op.status == "create":
            course = Course(**op.metadata.creation_values(term), last_updated=now)
            op.course, op.course_id = course, str(course.pk)
            courses.append(course)
            ids = [teacher_ids[key] for key in op.teacher_keys]
            links.extend(through(course_id=course.pk, teacher_id=pk) for pk in ids)
            op.changes["teachers"]["after"] = ids
        else:
            changed = tuple(sorted(set(op.changes) - {"last_updated"}))
            if not set(changed).issubset(CATALOG_UPDATE_FIELDS):
                raise CourseSyncError(f"Unexpected update for {op.identity}.")
            for field_name in changed:
                setattr(op.course, field_name, op.changes[field_name]["after"])
            op.course.last_updated = now
            updates[changed].append(op.course)
        op.changes["last_updated"]["after"] = now.isoformat()
        ledger.append(
            CatalogSyncChange(
                run=run,
                model_label="courses.course",
                object_id=op.course_id,
                before=(
                    {} if op.status == "create" else {k: v["before"] for k, v in op.changes.items()}
                ),
                after={k: v["after"] for k, v in op.changes.items()},
                evidence={"term": term.source, "identity": op.identity},
            )
        )

    manager = Course.objects.using(database)
    manager.bulk_create(courses, batch_size=250)
    through.objects.using(database).bulk_create(links, batch_size=500)
    for changed, rows in updates.items():
        count = manager.bulk_update(rows, [*changed, "last_updated"], batch_size=250)
        if count != len(rows):
            raise CourseSyncError("Not all locked courses were updated.")
    CatalogSyncChange.objects.using(database).bulk_create(ledger, batch_size=250)


def invalidate_catalog() -> None:
    cache.delete(COURSE_STATS_CACHE_KEY)
    invalidate_teacher_directory()


def synchronize_courses(
    source: SourceBundle,
    *,
    database: str = "default",
    apply: bool = False,
    reviewed: dict | None = None,
    expected_course_created: int | None = None,
    expected_course_updated: int | None = None,
    expected_teacher_created: int | None = None,
) -> SyncPlan:
    ensure_catalog_ready(database)
    if not apply:
        plan = build_sync_plan(source, database=database)
        plan.reviewed = _seal(plan, database)
        return plan
    expected = {
        "course_created": expected_course_created,
        "course_updated": expected_course_updated,
        "teacher_created": expected_teacher_created,
    }
    if None in expected.values():
        raise CourseSyncError("Apply requires all reviewed expected counts.")
    if reviewed is None:
        raise CourseSyncError("Apply requires the reviewed plan from this database.")

    with catalog_transaction(database, protect_course_identity=True, protect_teacher_identity=True):
        _acquire_advisory_lock(database)
        plan = build_sync_plan(source, lock_courses=True, database=database)
        plan.reviewed = _seal(plan, database)
        counts = plan.reviewed["payload"]["counts"]
        _verify_apply_counts(counts, expected)
        assert_reviewed_plan(reviewed, plan.reviewed)
        plan.applied = True
        if not any(expected.values()):
            return plan
        run = begin_run("courses", plan.reviewed, database)
        plan.run_id = str(run.pk)
        _apply_plan(plan, run, database)
        finalize_run(run, counts, database)
        commit_cache(run, invalidate_catalog, database)
    run.refresh_from_db(using=database)
    report_postprocess_failure(run.pk, run.postprocess_status, run.postprocess_error)
    return plan


def render_human_report(plan: SyncPlan) -> str:
    report = plan.as_dict()
    source = report["source"]
    term = report["term"]
    counts = report["counts"]
    lines = [
        f"Course synchronization ({report['mode']})",
        f"Source: {source['path']}",
        f"Source SHA-256: {source['sha256']}",
        f"Term: {term['source']} -> {term['year']}/{term['semester']}",
        f"Source records: {source['source_records']}",
        f"Selected records: {source['selected_records']}",
        f"Prepared records: {source['unique_records']}",
        f"Unchanged source records omitted: {source['unchanged_records']}",
        f"Subjects routed to historical review: {len(report['history_variants'])}",
        f"Fully or partly deferred subjects: {len(report['deferred'])}",
        f"Teacher exact matches: {counts['teacher_exact']}",
        f"Teachers {'created' if plan.applied else 'proposed for creation'}: {counts['teacher_created']}",
        f"Courses {'created' if plan.applied else 'proposed for creation'}: {counts['course_created']}",
        f"Courses {'updated' if plan.applied else 'proposed for update'}: {counts['course_updated']}",
        f"Courses unchanged: {counts['course_unchanged']}",
        "Protected-field changes: 0",
        "Collisions: 0",
        "Errors: 0",
    ]
    if plan.verified_run:
        lines.append(f"Verified prior run {plan.verified_run}. No writes.")
    if plan.planned_teachers:
        lines.append("Teachers proposed/created:")
        lines.extend(
            f"  - {teacher.name} [{teacher.department}] ({teacher.teacher_id or teacher.key})"
            for teacher in plan.planned_teachers
        )
    changed_operations = [op for op in plan.operations if op.status != "unchanged"]
    if changed_operations:
        lines.append("Course changes:")
        lines.extend(
            f"  - {operation.status} {operation.identity}: "
            f"{json.dumps(operation.changes, ensure_ascii=False, sort_keys=True, default=str)}"
            for operation in changed_operations
        )
    return "\n".join(lines)
