from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable


def make_course_record(
    *,
    term: str = "20253",
    subject_code: str = "ZZSYNC9001",
    title: str = "Synthetic Course Synchronization Fixture",
    department: str = "SYNTHETIC TEST DEPARTMENT",
    level: str = "1",
    credits: str = "3.0",
    staff: Iterable[str] = ("Sync Fixture Instructor",),
    teacher_sets: Iterable[Iterable[str]] | None = None,
    co_offering_department: str = "",
) -> dict[str, Any]:
    staff_names = list(staff)
    details: dict[str, Any] = {
        "subject_code": subject_code,
        "subject_title": title,
        "offering_department": department,
        "co_offering_department": co_offering_department,
        "category": "",
        "credits": credits,
        "level": level,
        "subject_groups": [{"group_type": "Elective"}],
        "component_codes": ["LEC", "LAB"],
        "teaching_staff": " + ".join(staff_names),
        "teaching_staff_all": staff_names,
    }
    if teacher_sets is not None:
        normalized_sets = [list(names) for names in teacher_sets]
        details["teaching_staff_classes"] = [
            {
                "main_type": "LEC",
                "main_staff": names,
                "staff": names,
            }
            for names in normalized_sets
        ]
        details["teaching_staff_all"] = [
            name for names in normalized_sets for name in names
        ]

    return {
        "yearsem_value": term,
        "yearsem_text": (
            f"{term[:4]}/{(int(term[:4]) + 1) % 100:02d} Semester {term[-1]}"
        ),
        "subject_code": subject_code,
        "subject_title": title,
        "subject_offering_department": department,
        "categories": ["Ug-CAR-A"],
        "subject_level": level,
        "credits": credits,
        "details": details,
    }


def write_json_source(path: Path, payload: object) -> tuple[Path, str]:
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    path.write_bytes(serialized)
    return path, hashlib.sha256(serialized).hexdigest()


def write_raw_source(path: Path, payload: bytes) -> tuple[Path, str]:
    path.write_bytes(payload)
    return path, hashlib.sha256(payload).hexdigest()
