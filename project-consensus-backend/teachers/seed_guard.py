"""Check legacy teacher input before a local reset or an actual seed migration."""
import json
from pathlib import Path


DATABASE = Path(__file__).resolve().parents[1] / "database"
MODERN_SOURCE = (
    "The current personnel directory is for reviewed incremental sync. "
    "For a fresh catalog, restore the verified baseline or build an isolated "
    "legacy seed with scripts/prepare_catalog_initialization.py (see README.md)."
)


def check_teacher_seed():
    if (DATABASE / "teacher-source-manifest.json").exists():
        raise ValueError(MODERN_SOURCE)
    directory = DATABASE / "teachers"
    if not directory.exists():
        return  # Public CI can intentionally run without the private submodule.
    # Match teachers.0002's nonrecursive selection, including JSON-only deployments.
    for path in sorted(directory.iterdir()):
        if not path.name.endswith(".json"):
            continue
        try:
            source = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ValueError(f"Invalid teacher seed JSON in {path.name}") from exc
        if not isinstance(source, dict) or not isinstance(source.get("teachers"), list):
            raise ValueError(f"Expected a teacher seed roster in {path.name}")
        if {"role_label", "dept_abbr", "source_url"} <= source.keys() or (
            "audit_status" in source and "people_pages" in source
        ):
            raise ValueError(f"{path.name}: {MODERN_SOURCE}")
        if any(not isinstance(row, dict) or not isinstance(row.get("name"), str)
               or not row["name"].strip() for row in source["teachers"]):
            raise ValueError(f"Invalid teacher seed record in {path.name}")


if __name__ == "__main__":
    try:
        check_teacher_seed()
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
