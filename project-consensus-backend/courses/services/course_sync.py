from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable

from django.db import connection, transaction
from django.db.models import Q
from django.db.models.functions import Trim, Upper
from django.utils import timezone

from courses.models import Course
from teachers.models import Teacher


TEACHER_MATCH_MIN_SCORE = 0.72
COURSE_SYNC_ADVISORY_LOCK_ID = 0x434F555253455359
MAIN_TEACHING_TYPES = {"LEC", "SEM", "LTL"}
SEMESTER_ORDER = {"spring": 1, "summer": 2, "fall": 3}

CATALOG_UPDATE_FIELDS = (
    "title",
    "department",
    "offering_department",
    "level",
    "credits",
    "teaching_type",
    "selection_category",
    "course_category",
    "terms",
    "term_year",
    "term_semester",
)

PROTECTED_FIELDS = (
    "course_id",
    "rating_score",
    "rating_reviews_count",
    "deleted_reviews_count",
    "rating_recommend_count",
    "rating_not_recommend_count",
    "attr_difficulty",
    "attr_workload",
    "attr_grading",
    "attr_gain",
    "ai_summary",
    "curriculum",
    "course_homepage_url",
    "syllabus_url",
)

_TITLE_PREFIXES = {
    "prof",
    "professor",
    "dr",
    "mr",
    "mrs",
    "ms",
    "miss",
    "assoc",
    "associate",
    "asst",
    "assistant",
    "ir",
    "capt",
}


class CourseSyncError(Exception):
    """Raised when a course synchronization cannot be completed safely."""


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
        return {
            "title": self.title,
            "department": self.department,
            "offering_department": self.offering_department,
            "level": self.level,
            "credits": self.credits,
            "teaching_type": self.teaching_type,
            "selection_category": self.selection_category,
            "course_category": self.course_category,
        }


@dataclass(frozen=True)
class PreparedRecord:
    index: int
    metadata: CourseMetadata
    teacher_name_sets: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class SourceBundle:
    path: Path
    sha256: str
    source_records: int
    selected_records: int
    unique_records: int
    duplicate_records: int
    term: AcademicTerm
    records: tuple[PreparedRecord, ...]


@dataclass(frozen=True)
class TeacherRef:
    key: str
    name: str
    department: str
    email: str = ""
    teacher_id: str | None = None
    teacher: Teacher | None = field(default=None, compare=False, repr=False)


@dataclass
class TeacherDecision:
    raw_name: str
    department: str
    method: str
    score: float | None
    teacher_key: str
    teacher_id: str | None
    teacher_name: str
    ambiguous_teacher_ids: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "raw_name": self.raw_name,
            "department": self.department,
            "method": self.method,
            "score": round(self.score, 6) if self.score is not None else None,
            "teacher_key": self.teacher_key,
            "teacher_id": self.teacher_id,
            "teacher_name": self.teacher_name,
            "ambiguous_teacher_ids": self.ambiguous_teacher_ids,
        }


@dataclass
class PlannedTeacher:
    key: str
    name: str
    department: str
    teacher_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "department": self.department,
            "teacher_id": self.teacher_id,
        }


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
    teacher_decisions: list[TeacherDecision]
    planned_teachers: list[PlannedTeacher]
    operations: list[CourseOperation]
    teacher_refs: dict[str, TeacherRef] = field(default_factory=dict, repr=False)
    applied: bool = False

    @property
    def counts(self) -> dict[str, int]:
        methods = [decision.method for decision in self.teacher_decisions]
        return {
            "teacher_exact": methods.count("exact"),
            "teacher_fuzzy": methods.count("fuzzy"),
            "teacher_reused_planned": methods.count("reused-planned"),
            "teacher_created": len(self.planned_teachers),
            "teacher_ambiguous": sum(
                bool(decision.ambiguous_teacher_ids)
                for decision in self.teacher_decisions
            ),
            "course_created": sum(op.status == "create" for op in self.operations),
            "course_updated": sum(op.status == "update" for op in self.operations),
            "course_unchanged": sum(op.status == "unchanged" for op in self.operations),
            "collisions": 0,
            "protected_field_changes": 0,
            "errors": 0,
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": "apply" if self.applied else "dry-run",
            "source": {
                "path": str(self.source.path),
                "sha256": self.source.sha256,
                "source_records": self.source.source_records,
                "selected_records": self.source.selected_records,
                "unique_records": self.source.unique_records,
                "duplicate_records": self.source.duplicate_records,
            },
            "term": {
                "source": self.source.term.source,
                "year": self.source.term.year,
                "semester": self.source.term.semester,
            },
            "counts": self.counts,
            "teacher_decisions": [
                decision.as_dict() for decision in self.teacher_decisions
            ],
            "teachers_to_create": [
                teacher.as_dict() for teacher in self.planned_teachers
            ],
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


def _normalize_subject_code(value: str) -> str:
    return value.strip().upper()


def _normalize_name(raw: str) -> str:
    if not raw:
        return ""
    text = raw.lower().strip()
    text = re.sub(r"[\.,;:_'`\-]+", " ", text)
    text = re.sub(r"[()\[\]{}]", " ", text)
    tokens = [token for token in text.split() if token not in _TITLE_PREFIXES]
    return " ".join(tokens)


def _reverse_two_token_name(normalized: str) -> str:
    tokens = normalized.split()
    if len(tokens) == 2:
        return f"{tokens[1]} {tokens[0]}"
    return normalized


def _simple_tokenize(text: str) -> list[str]:
    if not text:
        return []
    return [token for token in re.split(r"[^A-Za-z0-9]+", str(text).lower()) if token]


def _email_local_tokens(email: str | None) -> list[str]:
    if not email or "@" not in str(email):
        return []
    local = str(email).strip().split("@", 1)[0]
    return [
        cleaned
        for part in re.split(r"[.\-_+\s]+", local)
        if (cleaned := re.sub(r"[^A-Za-z0-9]", "", part).lower())
    ]


def _sort_name_tokens(normalized: str) -> str:
    return " ".join(sorted(token for token in normalized.split() if token))


def _teacher_similarity(raw_name: str, candidate: TeacherRef, department: str) -> float:
    query_norm = _normalize_name(raw_name)
    name_norm = _normalize_name(candidate.name)
    score = max(
        SequenceMatcher(None, name_norm, query_norm).ratio(),
        SequenceMatcher(None, name_norm, _reverse_two_token_name(query_norm)).ratio(),
        SequenceMatcher(
            None,
            _sort_name_tokens(name_norm),
            _sort_name_tokens(query_norm),
        ).ratio(),
    )
    query_tokens = set(_simple_tokenize(query_norm))
    email_tokens = set(_email_local_tokens(candidate.email))
    if query_tokens and email_tokens:
        overlap = len(query_tokens & email_tokens)
        if overlap:
            ratio = overlap / len(query_tokens)
            if ratio >= 1.0 or overlap >= 3:
                score += 0.20
            elif ratio >= 0.67 or overlap >= 2:
                score += 0.12
            else:
                score += 0.06
    if (
        department.strip()
        and candidate.department.strip()
        and department.strip().casefold() == candidate.department.strip().casefold()
    ):
        score += 0.03
    return score


def _is_ignored_staff_text(value: str) -> bool:
    normalized = str(value or "").strip().casefold()
    if normalized in {"n/a", "na", "not applicable", "tba", "to be announced"}:
        return True
    return "class canceled" in normalized or "class cancelled" in normalized


def _split_staff_names(value: str) -> list[str]:
    connector = re.compile(r"\s*(?:\+|&|/|\band\b|、|＆)\s*", re.IGNORECASE)
    result: list[str] = []
    for token in (part.strip() for part in connector.split(str(value)) if part.strip()):
        if _is_ignored_staff_text(token) or token.upper().startswith("GROUP["):
            continue
        if "," not in token:
            result.append(token)
            continue
        parts = [part.strip() for part in token.split(",") if part.strip()]
        for index in range(0, len(parts), 2):
            result.append(" ".join(parts[index : index + 2]))
    return result


def _collect_staff_names(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        if item is None:
            continue
        result.extend(_split_staff_names(str(item).strip()))
    return [name for name in result if name and not _is_ignored_staff_text(name)]


def _extract_teacher_names(record: dict[str, Any]) -> list[str]:
    details = record.get("details") or {}
    names_all = details.get("teaching_staff_all")
    if isinstance(names_all, list) and names_all:
        return _collect_staff_names(names_all)
    return _split_staff_names(str(details.get("teaching_staff") or "").strip())


def _name_sort_key(value: str) -> tuple[str, str]:
    return value.casefold(), value


def _deduplicate_name_sets(name_sets: Iterable[Iterable[str]]) -> list[list[str]]:
    result: list[list[str]] = []
    seen: set[tuple[str, ...]] = set()
    for names in name_sets:
        cleaned_names: list[str] = []
        seen_names: set[str] = set()
        for name in sorted(
            {name.strip() for name in names if name.strip()},
            key=_name_sort_key,
        ):
            normalized_name = name.casefold()
            if normalized_name not in seen_names:
                seen_names.add(normalized_name)
                cleaned_names.append(name)
        cleaned = tuple(cleaned_names)
        key = tuple(name.casefold() for name in cleaned)
        if key and key not in seen:
            seen.add(key)
            result.append(list(cleaned))
    return result


def _extract_teacher_name_sets(record: dict[str, Any]) -> list[list[str]]:
    details = record.get("details") or {}
    classes = details.get("teaching_staff_classes")
    if isinstance(classes, list) and classes:
        main_sets: OrderedDict[tuple[str, ...], set[str]] = OrderedDict()
        supportive: set[str] = set()
        for class_record in classes:
            if not isinstance(class_record, dict):
                continue
            main_type = str(class_record.get("main_type") or "").strip().upper()
            main_staff = _collect_staff_names(class_record.get("main_staff"))
            staff = _collect_staff_names(class_record.get("staff"))
            if main_type in MAIN_TEACHING_TYPES and main_staff:
                key = tuple(sorted(main_staff, key=_name_sort_key))
                main_sets.setdefault(key, set()).update(main_staff)
            else:
                supportive.update(staff)

        all_main_names = {name for names in main_sets for name in names}
        for group in details.get("teaching_staff_groups") or []:
            if isinstance(group, dict):
                supportive.update(
                    name
                    for name in _collect_staff_names(group.get("staff"))
                    if name not in all_main_names
                )
        supportive.update(
            name
            for name in _collect_staff_names(details.get("teaching_staff_all"))
            if name not in all_main_names
        )
        if main_sets:
            return _deduplicate_name_sets(
                set(main_names) | supportive for main_names in main_sets.values()
            )
        if supportive:
            return _deduplicate_name_sets([supportive])

    groups = details.get("teaching_staff_groups")
    if isinstance(groups, list) and groups:
        group_sets = [
            _collect_staff_names(group.get("staff"))
            for group in groups
            if isinstance(group, dict)
        ]
        if deduplicated := _deduplicate_name_sets(group_sets):
            return deduplicated

    names = _extract_teacher_names(record)
    return [names] if names else []


def _compute_course_category(record: dict[str, Any]) -> str:
    details = record.get("details") or {}
    raw_category = str(details.get("category") or "").strip()
    categories = record.get("categories")
    if isinstance(categories, list) and categories:
        items = [
            str(item).strip()
            for item in categories
            if item is not None and str(item).strip()
        ]
    elif raw_category:
        items = [
            part.strip()
            for part in re.split(r"[\r\n\t]+", raw_category)
            if part.strip()
        ]
    else:
        return ""

    car_codes: list[str] = []
    language_codes: list[str] = []
    special_codes: list[str] = []
    others: list[str] = []

    def add_unique(target: list[str], value: str) -> None:
        if value not in target:
            target.append(value)

    def process(token: str) -> None:
        if re.search(r"(?i)\bhd\s*-\s*car\s*-\s*[a-z]", token):
            return
        car_match = re.search(r"(?i)\bug\s*-\s*car\s*-\s*([A-Z])\b", token)
        if car_match:
            add_unique(car_codes, car_match.group(1).upper())
            return

        lowered = token.lower()
        if re.search(r"^\s*hd\b.*\blanguage\b.*commu\w*", lowered):
            return
        if re.search(r"^\s*ug\b.*\bchinese\b.*\blanguage\b.*commu\w*", lowered):
            add_unique(special_codes, "Ug CLC")
            return
        if re.search(r"^\s*ug\b.*\benglish\b.*\blanguage\b.*commu\w*", lowered):
            add_unique(special_codes, "Ug ELC")
            return

        language_initial = (
            "E" if "english" in lowered else "C" if "chinese" in lowered else None
        )
        if language_initial:
            found_language_requirement = False
            if re.search(r"read\w*", lowered):
                add_unique(language_codes, f"{language_initial}R")
                found_language_requirement = True
            if re.search(r"writ\w*", lowered):
                add_unique(language_codes, f"{language_initial}W")
                found_language_requirement = True
            if found_language_requirement:
                return
        if re.search(r"china\s*stud\w*\s*require\w*", lowered):
            add_unique(special_codes, "CSR")
            return
        add_unique(others, token)

    for item in items:
        for token in re.split(r"\s*\+\s*", item):
            if token.strip():
                process(token.strip())

    tokens: list[str] = []
    if car_codes:
        tokens.append("CAR-" + "/".join(car_codes))
    if language_codes:
        tokens.append("/".join(language_codes))
    tokens.extend(special_codes)
    tokens.extend(others)
    result = "+".join(tokens)
    if not result and raw_category and not re.search(r"[\r\n\t]", raw_category):
        return raw_category
    return result


def _compute_teaching_type(record: dict[str, Any]) -> str:
    details = record.get("details") or {}
    teaching_types: set[str] = set()

    def add(value: object) -> None:
        normalized = re.sub(r"[^A-Z0-9]", "", str(value or "").replace(" ", "").upper())
        if normalized:
            teaching_types.add(normalized)

    for component in details.get("component_codes") or []:
        add(component)
    for key in ("classes", "teaching_staff_classes"):
        for class_record in details.get(key) or []:
            if isinstance(class_record, dict):
                add(class_record.get("main_type"))

    preferred = ["LEC", "SEM", "LTL", "TUT", "LAB"]
    ordered = [item for item in preferred if item in teaching_types]
    ordered.extend(sorted(teaching_types - set(preferred)))
    return "+".join(ordered)


def _scalar_string(value: object, field_name: str, record_index: int) -> str:
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise CourseSyncError(f"Record {record_index} has non-scalar {field_name}.")
    return str(value).strip()


def _validate_max_length(
    value: str, maximum: int, field_name: str, record_index: int
) -> None:
    if len(value) > maximum:
        raise CourseSyncError(
            f"Record {record_index} {field_name} exceeds {maximum} characters."
        )


def _validate_scalar_list(
    value: object,
    field_name: str,
    record_index: int,
) -> None:
    if value is None:
        return
    if not isinstance(value, list):
        raise CourseSyncError(f"Record {record_index} {field_name} must be a list.")
    for item_index, item in enumerate(value):
        if item is not None and (
            isinstance(item, bool) or not isinstance(item, (str, int, float))
        ):
            raise CourseSyncError(
                f"Record {record_index} {field_name}[{item_index}] must be scalar."
            )


def _validate_staff_records(
    value: object,
    field_name: str,
    record_index: int,
    *,
    include_main_staff: bool,
) -> None:
    if value is None:
        return
    if not isinstance(value, list):
        raise CourseSyncError(f"Record {record_index} {field_name} must be a list.")
    for item_index, item in enumerate(value):
        if not isinstance(item, dict):
            raise CourseSyncError(
                f"Record {record_index} {field_name}[{item_index}] must be an object."
            )
        if "main_type" in item:
            _scalar_string(
                item.get("main_type"),
                f"{field_name}[{item_index}].main_type",
                record_index,
            )
        _validate_scalar_list(
            item.get("staff"),
            f"{field_name}[{item_index}].staff",
            record_index,
        )
        if include_main_staff:
            _validate_scalar_list(
                item.get("main_staff"),
                f"{field_name}[{item_index}].main_staff",
                record_index,
            )


def _validate_mapped_record_structure(
    record: dict[str, Any],
    details: dict[str, Any],
    record_index: int,
) -> None:
    for key in (
        "yearsem_value",
        "subject_offering_department",
        "subject_level",
        "credits",
    ):
        if key in record:
            _scalar_string(record.get(key), key, record_index)
    for key in (
        "offering_department",
        "co_offering_department",
        "level",
        "credits",
    ):
        if key in details:
            _scalar_string(details.get(key), f"details.{key}", record_index)
    _validate_scalar_list(record.get("categories"), "categories", record_index)
    _validate_scalar_list(
        details.get("component_codes"), "component_codes", record_index
    )
    _validate_scalar_list(
        details.get("teaching_staff_all"), "teaching_staff_all", record_index
    )
    if "teaching_staff" in details:
        _scalar_string(details.get("teaching_staff"), "teaching_staff", record_index)
    if "category" in details:
        _scalar_string(details.get("category"), "category", record_index)

    subject_groups = details.get("subject_groups")
    if subject_groups is not None:
        if not isinstance(subject_groups, list):
            raise CourseSyncError(
                f"Record {record_index} subject_groups must be a list."
            )
        for group_index, group in enumerate(subject_groups):
            if not isinstance(group, dict):
                raise CourseSyncError(
                    f"Record {record_index} subject_groups[{group_index}] must be an object."
                )
            if "group_type" in group:
                _scalar_string(
                    group.get("group_type"),
                    f"subject_groups[{group_index}].group_type",
                    record_index,
                )

    _validate_staff_records(
        details.get("teaching_staff_classes"),
        "teaching_staff_classes",
        record_index,
        include_main_staff=True,
    )
    _validate_staff_records(
        details.get("teaching_staff_groups"),
        "teaching_staff_groups",
        record_index,
        include_main_staff=False,
    )

    classes = details.get("classes")
    if classes is not None:
        if not isinstance(classes, list):
            raise CourseSyncError(f"Record {record_index} classes must be a list.")
        for class_index, class_record in enumerate(classes):
            if not isinstance(class_record, dict):
                raise CourseSyncError(
                    f"Record {record_index} classes[{class_index}] must be an object."
                )
            if "main_type" in class_record:
                _scalar_string(
                    class_record.get("main_type"),
                    f"classes[{class_index}].main_type",
                    record_index,
                )


def _prepare_record(record: dict[str, Any], record_index: int) -> PreparedRecord:
    details = record.get("details")
    if not isinstance(details, dict):
        raise CourseSyncError(f"Record {record_index} details must be an object.")
    _validate_mapped_record_structure(record, details, record_index)

    subject_code = _normalize_subject_code(
        _scalar_string(record.get("subject_code"), "subject_code", record_index)
    )
    title = _scalar_string(record.get("subject_title"), "subject_title", record_index)
    if not subject_code or not title:
        raise CourseSyncError(
            f"Record {record_index} must contain a subject code and title."
        )

    offering_department = _scalar_string(
        details.get("offering_department") or record.get("subject_offering_department"),
        "offering_department",
        record_index,
    )
    department = _scalar_string(
        record.get("subject_offering_department") or offering_department,
        "department",
        record_index,
    )
    level = _scalar_string(
        record.get("subject_level") or details.get("level"),
        "level",
        record_index,
    )
    credits = _scalar_string(
        record.get("credits") or details.get("credits"),
        "credits",
        record_index,
    )
    if level and level not in Course.Level.values:
        raise CourseSyncError(f"Record {record_index} has invalid level {level!r}.")

    selection_category = ""
    subject_groups = details.get("subject_groups") or []
    if not isinstance(subject_groups, list):
        raise CourseSyncError(f"Record {record_index} subject_groups must be a list.")
    for group in subject_groups:
        if isinstance(group, dict):
            selection_category = _scalar_string(
                group.get("group_type"), "selection_category", record_index
            )
            if selection_category:
                break

    co_offering_department = _scalar_string(
        details.get("co_offering_department"),
        "co_offering_department",
        record_index,
    )
    if co_offering_department.upper() == "INDUSTRIAL CENTRE":
        teacher_name_sets = [[co_offering_department or "INDUSTRIAL CENTRE"]]
    else:
        teacher_name_sets = _extract_teacher_name_sets(record)

    teaching_type = _compute_teaching_type(record)
    course_category = _compute_course_category(record)
    values_and_limits = (
        (subject_code, 64, "subject_code"),
        (title, 200, "subject_title"),
        (department, 200, "department"),
        (offering_department, 200, "offering_department"),
        (level, 1, "level"),
        (credits, 20, "credits"),
        (teaching_type, 100, "teaching_type"),
        (selection_category, 100, "selection_category"),
        (course_category, 100, "course_category"),
    )
    for value, maximum, field_name in values_and_limits:
        _validate_max_length(value, maximum, field_name, record_index)
    for name_set in teacher_name_sets:
        for teacher_name in name_set:
            _validate_max_length(teacher_name, 100, "teacher name", record_index)

    metadata = CourseMetadata(
        subject_code=subject_code,
        title=title,
        department=department,
        offering_department=offering_department,
        level=level,
        credits=credits,
        teaching_type=teaching_type,
        selection_category=selection_category,
        course_category=course_category,
    )
    return PreparedRecord(
        index=record_index,
        metadata=metadata,
        teacher_name_sets=tuple(tuple(names) for names in teacher_name_sets),
    )


def load_course_source(
    source_path: Path,
    term: str,
    expected_sha256: str,
    expected_records: int,
) -> SourceBundle:
    path = Path(source_path).expanduser().resolve()
    academic_term = parse_academic_term(term)
    expected_hash = str(expected_sha256 or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
        raise CourseSyncError("Expected SHA-256 must be 64 hexadecimal characters.")
    if expected_records < 0:
        raise CourseSyncError("Expected record count cannot be negative.")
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
        payload = json.loads(source_bytes)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise CourseSyncError(f"Unable to parse course source JSON: {error}") from error
    if not isinstance(payload, list):
        raise CourseSyncError("Course source JSON must be a top-level list.")
    for index, record in enumerate(payload):
        if not isinstance(record, dict):
            raise CourseSyncError(f"Source record {index} must be an object.")

    selected = [
        (index, record)
        for index, record in enumerate(payload)
        if str(record.get("yearsem_value") or "").strip() == academic_term.source
    ]
    if len(selected) != expected_records:
        raise CourseSyncError(
            f"Term {academic_term.source} record count mismatch: "
            f"expected {expected_records}, got {len(selected)}."
        )

    seen_records: set[str] = set()
    prepared: list[PreparedRecord] = []
    duplicate_records = 0
    for index, record in selected:
        canonical_record = json.dumps(
            record,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        if canonical_record in seen_records:
            duplicate_records += 1
            continue
        seen_records.add(canonical_record)
        prepared.append(_prepare_record(record, index))

    return SourceBundle(
        path=path,
        sha256=actual_hash,
        source_records=len(payload),
        selected_records=len(selected),
        unique_records=len(prepared),
        duplicate_records=duplicate_records,
        term=academic_term,
        records=tuple(prepared),
    )


class TeacherResolver:
    def __init__(self) -> None:
        self.decisions: list[TeacherDecision] = []
        self.planned_teachers: OrderedDict[str, PlannedTeacher] = OrderedDict()
        self.refs_by_key: dict[str, TeacherRef] = {}
        self._planned_by_exact_name: dict[str, TeacherRef] = {}

    @staticmethod
    def _from_teacher(teacher: Teacher) -> TeacherRef:
        teacher_id = str(teacher.pk)
        return TeacherRef(
            key=f"existing:{teacher_id}",
            teacher_id=teacher_id,
            name=teacher.name,
            department=teacher.department or "",
            email=teacher.email or "",
            teacher=teacher,
        )

    @staticmethod
    def _matches_primary(ref: TeacherRef, tokens: list[str]) -> bool:
        name = ref.name.casefold()
        email = ref.email.casefold()
        return all(token in name for token in tokens) or all(
            token in email for token in tokens
        )

    @staticmethod
    def _matches_fallback(ref: TeacherRef, token: str) -> bool:
        lowered_token = token.casefold()
        return (
            lowered_token in ref.name.casefold()
            or lowered_token in ref.email.casefold()
        )

    def _database_primary_candidates(self, tokens: list[str]) -> list[TeacherRef]:
        if not tokens:
            return []
        name_query = Q()
        email_query = Q()
        for token in tokens:
            name_query &= Q(name__icontains=token)
            email_query &= Q(email__icontains=token)
        return [
            self._from_teacher(teacher)
            for teacher in Teacher.objects.filter(name_query | email_query)
            .only("id", "name", "department", "email")
            .order_by("id")[:50]
        ]

    def _database_fallback_candidates(self, token: str) -> list[TeacherRef]:
        return [
            self._from_teacher(teacher)
            for teacher in Teacher.objects.filter(
                Q(name__icontains=token) | Q(email__icontains=token)
            )
            .only("id", "name", "department", "email")
            .order_by("id")[:50]
        ]

    def _planned_primary_candidates(self, tokens: list[str]) -> list[TeacherRef]:
        return [
            ref
            for ref in self.refs_by_key.values()
            if ref.teacher_id is None and self._matches_primary(ref, tokens)
        ]

    def _planned_fallback_candidates(self, token: str) -> list[TeacherRef]:
        return [
            ref
            for ref in self.refs_by_key.values()
            if ref.teacher_id is None and self._matches_fallback(ref, token)
        ]

    def _candidates(self, tokens: list[str]) -> list[TeacherRef]:
        if not tokens:
            return []
        candidates = self._database_primary_candidates(tokens)
        candidates.extend(self._planned_primary_candidates(tokens))
        if not candidates:
            candidates = self._database_fallback_candidates(tokens[0])
            candidates.extend(self._planned_fallback_candidates(tokens[0]))
        return sorted(candidates, key=lambda ref: ref.key)

    def resolve(self, raw_name: str, department: str) -> TeacherRef:
        name = str(raw_name or "").strip()
        if not name:
            raise CourseSyncError("Cannot resolve an empty teacher name.")
        normalized = _normalize_name(name)
        tokens = normalized.split()
        candidates = self._candidates(tokens)

        scored = [
            (_teacher_similarity(name, candidate, department), candidate)
            for candidate in candidates
        ]
        scored.sort(key=lambda item: (-item[0], item[1].key))
        if scored and scored[0][0] >= TEACHER_MATCH_MIN_SCORE:
            best_score, chosen = scored[0]
            tied = [
                candidate
                for score, candidate in scored
                if abs(score - best_score) < 1e-12
            ]
            ambiguous_ids = sorted(
                candidate.teacher_id
                for candidate in tied
                if candidate.teacher_id is not None
            )
            if len(tied) < 2:
                ambiguous_ids = []
            if chosen.teacher_id is None:
                method = "reused-planned"
            elif chosen.name.strip().casefold() == name.casefold():
                method = "exact"
            else:
                method = "fuzzy"
            self.refs_by_key.setdefault(chosen.key, chosen)
            self.decisions.append(
                TeacherDecision(
                    raw_name=name,
                    department=department,
                    method=method,
                    score=best_score,
                    teacher_key=chosen.key,
                    teacher_id=chosen.teacher_id,
                    teacher_name=chosen.name,
                    ambiguous_teacher_ids=ambiguous_ids,
                )
            )
            return chosen

        exact_existing = list(
            Teacher.objects.filter(name__iexact=name)
            .only("id", "name", "department", "email")
            .order_by("id")
        )
        if exact_existing:
            chosen = self._from_teacher(exact_existing[0])
            self.refs_by_key.setdefault(chosen.key, chosen)
            ambiguous_ids = [str(teacher.pk) for teacher in exact_existing]
            if len(ambiguous_ids) < 2:
                ambiguous_ids = []
            self.decisions.append(
                TeacherDecision(
                    raw_name=name,
                    department=department,
                    method="exact",
                    score=None,
                    teacher_key=chosen.key,
                    teacher_id=chosen.teacher_id,
                    teacher_name=chosen.name,
                    ambiguous_teacher_ids=ambiguous_ids,
                )
            )
            return chosen

        exact_key = name.casefold()
        if exact_key in self._planned_by_exact_name:
            chosen = self._planned_by_exact_name[exact_key]
            self.decisions.append(
                TeacherDecision(
                    raw_name=name,
                    department=department,
                    method="reused-planned",
                    score=None,
                    teacher_key=chosen.key,
                    teacher_id=None,
                    teacher_name=chosen.name,
                )
            )
            return chosen

        key_digest = hashlib.sha256(exact_key.encode("utf-8")).hexdigest()
        planned_key = f"planned:{key_digest}"
        suffix = 1
        while planned_key in self.refs_by_key:
            suffix += 1
            planned_key = f"planned:{key_digest}:{suffix}"
        chosen = TeacherRef(
            key=planned_key,
            name=name,
            department=department,
        )
        self.refs_by_key[chosen.key] = chosen
        self._planned_by_exact_name[exact_key] = chosen
        self.planned_teachers[chosen.key] = PlannedTeacher(
            key=chosen.key,
            name=name,
            department=department,
        )
        self.decisions.append(
            TeacherDecision(
                raw_name=name,
                department=department,
                method="planned-create",
                score=None,
                teacher_key=chosen.key,
                teacher_id=None,
                teacher_name=name,
            )
        )
        return chosen


def _identity_label(subject_code: str, teacher_keys: tuple[str, ...]) -> str:
    teachers = ",".join(teacher_keys) if teacher_keys else "teacherless"
    return f"{subject_code}|{teachers}"


def _course_term_values(
    course: Course,
    imported_term: AcademicTerm,
) -> tuple[list[Any], int, str]:
    if not isinstance(course.terms, list):
        raise CourseSyncError(
            f"Existing course {course.pk} has invalid non-list terms data."
        )
    existing_terms = list(course.terms)
    new_term = imported_term.as_dict()
    term_exists = any(
        isinstance(value, dict)
        and str(value.get("year")) == str(imported_term.year)
        and str(value.get("semester") or "").casefold() == imported_term.semester
        for value in existing_terms
    )
    if not term_exists:
        existing_terms.append(new_term)

    known_terms: list[tuple[int, str]] = [
        (course.term_year, course.term_semester),
        (imported_term.year, imported_term.semester),
    ]
    for value in existing_terms:
        if not isinstance(value, dict):
            continue
        try:
            year = int(value.get("year"))
        except (TypeError, ValueError):
            continue
        semester = str(value.get("semester") or "").casefold()
        if semester in SEMESTER_ORDER:
            known_terms.append((year, semester))
    latest_year, latest_semester = max(
        known_terms,
        key=lambda value: (value[0], SEMESTER_ORDER.get(value[1], 0)),
    )
    return existing_terms, latest_year, latest_semester


def _existing_courses_by_identity(
    subject_codes: set[str],
    *,
    lock_courses: bool,
) -> dict[tuple[str, tuple[str, ...]], list[Course]]:
    if not subject_codes:
        return {}
    queryset = (
        Course.objects.annotate(_sync_subject_code=Upper(Trim("subject_code")))
        .filter(_sync_subject_code__in=subject_codes)
        .order_by("course_id")
        .prefetch_related("teachers")
    )
    if lock_courses:
        queryset = queryset.select_for_update()
    courses_by_identity: dict[tuple[str, tuple[str, ...]], list[Course]] = {}
    for course in queryset:
        teacher_keys = tuple(
            sorted(f"existing:{teacher.pk}" for teacher in course.teachers.all())
        )
        key = (_normalize_subject_code(course.subject_code), teacher_keys)
        courses_by_identity.setdefault(key, []).append(course)
    return courses_by_identity


def _created_course_changes(
    metadata: CourseMetadata,
    teacher_keys: tuple[str, ...],
    term: AcademicTerm,
) -> dict[str, dict[str, Any]]:
    values: dict[str, Any] = {
        "subject_code": metadata.subject_code,
        **metadata.update_values(),
        "terms": [term.as_dict()],
        "term_year": term.year,
        "term_semester": term.semester,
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
    terms, latest_year, latest_semester = _course_term_values(course, term)
    desired: dict[str, Any] = {
        **metadata.update_values(),
        "terms": terms,
        "term_year": latest_year,
        "term_semester": latest_semester,
    }
    changes: dict[str, dict[str, Any]] = {}
    for field_name in CATALOG_UPDATE_FIELDS:
        before = getattr(course, field_name)
        after = desired[field_name]
        if before != after:
            changes[field_name] = {"before": before, "after": after}
    if changes:
        changes["last_updated"] = {
            "before": course.last_updated,
            "after": "set-at-apply",
        }
    return changes


def build_sync_plan(source: SourceBundle, *, lock_courses: bool = False) -> SyncPlan:
    resolver = TeacherResolver()
    merged: OrderedDict[
        tuple[str, tuple[str, ...]],
        tuple[CourseMetadata, tuple[TeacherRef, ...]],
    ] = OrderedDict()

    for record in source.records:
        name_sets: Iterable[tuple[str, ...]] = record.teacher_name_sets or ((),)
        for names in name_sets:
            refs_by_key: dict[str, TeacherRef] = {}
            for name in names:
                teacher_ref = resolver.resolve(name, record.metadata.department)
                refs_by_key[teacher_ref.key] = teacher_ref
            refs = tuple(refs_by_key[key] for key in sorted(refs_by_key))
            teacher_keys = tuple(ref.key for ref in refs)
            merged[(record.metadata.subject_code, teacher_keys)] = (
                record.metadata,
                refs,
            )

    existing_courses = _existing_courses_by_identity(
        {identity[0] for identity in merged},
        lock_courses=lock_courses,
    )
    operations: list[CourseOperation] = []
    for (subject_code, teacher_keys), (metadata, _refs) in merged.items():
        identity = (subject_code, teacher_keys)
        matches = existing_courses.get(identity, [])
        identity_label = _identity_label(subject_code, teacher_keys)
        if len(matches) > 1:
            course_ids = ", ".join(str(course.pk) for course in matches)
            raise CourseSyncError(
                f"Multiple existing courses match {identity_label}: {course_ids}."
            )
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

    return SyncPlan(
        source=source,
        teacher_decisions=resolver.decisions,
        planned_teachers=list(resolver.planned_teachers.values()),
        operations=operations,
        teacher_refs=resolver.refs_by_key,
    )


def _acquire_advisory_lock() -> None:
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


def _verify_apply_counts(
    plan: SyncPlan,
    expected_course_created: int,
    expected_course_updated: int,
    expected_teacher_created: int,
) -> None:
    expected = {
        "course_created": expected_course_created,
        "course_updated": expected_course_updated,
        "teacher_created": expected_teacher_created,
    }
    for name, value in expected.items():
        if value < 0:
            raise CourseSyncError(f"Expected {name} count cannot be negative.")
        actual = plan.counts[name]
        if actual != value:
            raise CourseSyncError(
                f"Apply count mismatch for {name}: expected {value}, got {actual}."
            )


def _apply_plan(plan: SyncPlan) -> None:
    teachers_by_key: dict[str, Teacher] = {
        key: ref.teacher
        for key, ref in plan.teacher_refs.items()
        if ref.teacher is not None
    }
    for planned_teacher in plan.planned_teachers:
        teacher = Teacher.objects.create(
            name=planned_teacher.name,
            department=planned_teacher.department,
        )
        planned_teacher.teacher_id = str(teacher.pk)
        teachers_by_key[planned_teacher.key] = teacher
    for decision in plan.teacher_decisions:
        if decision.teacher_id is None and decision.teacher_key in teachers_by_key:
            decision.teacher_id = str(teachers_by_key[decision.teacher_key].pk)

    now = timezone.now()
    for operation in plan.operations:
        if operation.status == "unchanged":
            continue
        if operation.status == "create":
            metadata = operation.metadata
            course = Course.objects.create(
                subject_code=metadata.subject_code,
                title=metadata.title,
                department=metadata.department,
                offering_department=metadata.offering_department,
                level=metadata.level,
                credits=metadata.credits,
                teaching_type=metadata.teaching_type,
                selection_category=metadata.selection_category,
                course_category=metadata.course_category,
                term_year=plan.source.term.year,
                term_semester=plan.source.term.semester,
                terms=[plan.source.term.as_dict()],
                last_updated=now,
            )
            course.teachers.set(
                [teachers_by_key[key] for key in operation.teacher_keys]
            )
            operation.course = course
            operation.course_id = str(course.pk)
            operation.changes["teachers"]["after"] = [
                str(teachers_by_key[key].pk) for key in operation.teacher_keys
            ]
            operation.changes["last_updated"]["after"] = now
            continue

        course = operation.course
        if course is None:
            raise CourseSyncError(f"Missing existing course for {operation.identity}.")
        changed_fields: list[str] = []
        for field_name, change in operation.changes.items():
            if field_name == "last_updated":
                continue
            if field_name not in CATALOG_UPDATE_FIELDS:
                raise CourseSyncError(
                    f"Unexpected update field {field_name} for {operation.identity}."
                )
            setattr(course, field_name, change["after"])
            changed_fields.append(field_name)
        course.last_updated = now
        course.save(update_fields=[*changed_fields, "last_updated"])
        operation.changes["last_updated"]["after"] = now
    plan.applied = True


def synchronize_courses(
    source: SourceBundle,
    *,
    apply: bool = False,
    expected_course_created: int | None = None,
    expected_course_updated: int | None = None,
    expected_teacher_created: int | None = None,
) -> SyncPlan:
    if not apply:
        return build_sync_plan(source)
    if None in (
        expected_course_created,
        expected_course_updated,
        expected_teacher_created,
    ):
        raise CourseSyncError("Apply requires all reviewed expected counts.")

    with transaction.atomic():
        _acquire_advisory_lock()
        plan = build_sync_plan(source, lock_courses=True)
        _verify_apply_counts(
            plan,
            expected_course_created=int(expected_course_created),
            expected_course_updated=int(expected_course_updated),
            expected_teacher_created=int(expected_teacher_created),
        )
        _apply_plan(plan)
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
        f"Unique selected records: {source['unique_records']}",
        f"Exact duplicates removed: {source['duplicate_records']}",
        f"Teacher exact matches: {counts['teacher_exact']}",
        f"Teacher fuzzy matches: {counts['teacher_fuzzy']}",
        f"Teacher planned reuses: {counts['teacher_reused_planned']}",
        f"Teachers {'created' if plan.applied else 'proposed for creation'}: {counts['teacher_created']}",
        f"Teacher ambiguities: {counts['teacher_ambiguous']}",
        f"Courses {'created' if plan.applied else 'proposed for creation'}: {counts['course_created']}",
        f"Courses {'updated' if plan.applied else 'proposed for update'}: {counts['course_updated']}",
        f"Courses unchanged: {counts['course_unchanged']}",
        "Protected-field changes: 0",
        "Collisions: 0",
        "Errors: 0",
    ]
    if plan.planned_teachers:
        lines.append("Teachers proposed/created:")
        lines.extend(
            f"  - {teacher.name} [{teacher.department}] ({teacher.teacher_id or teacher.key})"
            for teacher in plan.planned_teachers
        )
    fuzzy_or_ambiguous = [
        decision
        for decision in plan.teacher_decisions
        if decision.method == "fuzzy" or decision.ambiguous_teacher_ids
    ]
    if fuzzy_or_ambiguous:
        lines.append("Fuzzy or ambiguous teacher decisions:")
        lines.extend(
            "  - "
            f"{decision.raw_name} -> {decision.teacher_name} "
            f"(score={decision.score}, alternatives={decision.ambiguous_teacher_ids})"
            for decision in fuzzy_or_ambiguous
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
