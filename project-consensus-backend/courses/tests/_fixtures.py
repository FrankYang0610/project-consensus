from __future__ import annotations

import hashlib
import json
from pathlib import Path
from core.catalog_sync import content_hash


def make_course_record(
    *, subject_code="ZZSYNC9001", title="Synthetic Course",
    department="SYNTHETIC TEST DEPARTMENT", level="1", credits="3.0",
    staff=(), teacher_sets=None, existing=False,
):
    metadata = dict(
        subject_code=subject_code, title=title, department=department,
        offering_department=department, level=level, credits=credits,
        selection_category="Elective", teaching_type="LEC+LAB", course_category="CAR-A",
    )
    teachers, groups = {}, []
    for names in teacher_sets or [staff]:
        keys = []
        for name in names:
            key = content_hash([name, "", department])[:16]
            teachers[key] = dict(name=name, department=department, email="", labels=[name],
                                 kind="existing" if existing else "roster")
            keys.append(key)
        groups.append(keys)
    return dict(metadata=metadata, variants=1, teacher_sets=groups), teachers


def make_release(records, term="20253"):
    count = len(records)
    document = {
        "schema": "course-update-v1",
        "source": dict(archive_sha256="1" * 64, raw_sha256="2" * 64, merged_sha256="3" * 64,
                       seed_sha256="4" * 64, reference_raw_sha256="5" * 64,
                       raw_records=count, merged_records=count),
        "teachers": {key: teacher for _, rows in records for key, teacher in rows.items()},
        "terms": {term: dict(raw_records=count, unchanged_records=0, deferred=[],
                             subjects=[item for item, _ in records])},
    }
    document["content_sha256"] = content_hash(document)
    return document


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
