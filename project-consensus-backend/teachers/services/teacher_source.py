"""Strict, offline adapters for legacy and current PolyU teacher releases."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit, urlunsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email
from teachers.services.teacher_department_evidence import (
    DepartmentEvidenceError, collect_body_evidence_inputs, collect_receipt_evidence_inputs, safe_package_file,
)


class TeacherSyncError(ValueError):
    pass


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def canonical_url(value: str) -> str:
    parts = urlsplit(value.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query, ""))


def personal_profile_identifier(value: str) -> str:
    """Only official personal-page URLs can nominate an existing UUID.

    An external homepage remains a usable source field/reference. Equality to
    an old reference is not independent person ownership evidence. This shape
    check also excludes generic official roster URLs and URL credentials;
    it does not fetch a page or certify whose name appears on that page.
    """
    if not value:
        return ""
    parts = urlsplit(value.strip())
    host = (parts.hostname or "").lower()
    if (parts.scheme.lower() not in {"http", "https"}
            or parts.username is not None or parts.password is not None
            or not (host == "polyu.edu.hk" or host.endswith(".polyu.edu.hk"))):
        return ""
    path = [item.casefold() for item in parts.path.split("/") if item]
    rosters = {"academic-staff", "academic-and-teaching-staff", "academic-and-research-staff",
               "supporting-staff", "administrative-staff", "technical-staff", "research-staff",
               "research-students", "academic-advisors", "honorary-staff", "people", "persons", "person"}
    for index, segment in enumerate(path):
        remaining = len(path) - index - 1
        if ((segment == "people" and remaining >= 2)
                or (segment in {"persons", "person"} and remaining == 1)):
            if path[-1] not in rosters:
                return canonical_url(value)
    return ""


def name_tokens(value: str) -> tuple[str, ...]:
    titles = {"prof", "professor", "dr", "mr", "mrs", "ms", "miss", "associate", "assistant", "asst", "assoc", "ir"}
    return tuple(sorted(token for token in re.findall(r"[^\W_]+", value.casefold()) if token not in titles))


def _text(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return "\n".join(item.strip() for item in value if item.strip())
    raise TeacherSyncError(f"{label}: expected string, string list, or null; got {type(value).__name__}")


def _scalar(value: Any, label: str) -> str | None:
    if value is not None and not isinstance(value, str):
        raise TeacherSyncError(f"{label}: expected string or null; got {type(value).__name__}")
    return value.strip() if isinstance(value, str) else None


def _presence(value: Any) -> str:
    """Describe the supplied value, independently of any converted target field."""
    if value is None:
        return "null"
    if isinstance(value, str) and not value.strip():
        return "empty_string"
    if isinstance(value, list):
        if not value:
            return "empty_list"
        if all(isinstance(item, str) and not item.strip() for item in value):
            return "blank_list"
    return "value"


def email_identifier(value: str) -> str:
    """Retain malformed published email as evidence, never as an identity key."""
    try:
        validate_email(value)
    except ValidationError:
        return ""
    return value.casefold()


DOCUMENT_SCOPE_FIELDS = ("dept_abbr", "dept_name", "role_label", "source_url", "last_updated")


def _source_scope(raw: dict[str, Any], document_scope: dict[str, Any], label: str) -> tuple[str, str, str]:
    """Read explicit roster metadata without changing the original person row."""
    department = _scalar(raw.get("department", raw.get("dept_name")), f"{label}.department") or ""
    document_department = _scalar(document_scope.get("dept_name"), f"{label}.document.dept_name") or ""
    role = _scalar(raw.get("role_category"), f"{label}.role_category") or ""
    document_role = _scalar(document_scope.get("role_label"), f"{label}.document.role_label") or ""
    source_url = _scalar(raw.get("source_url"), f"{label}.source_url") or ""
    document_url = _scalar(document_scope.get("source_url"), f"{label}.document.source_url") or ""
    for key, row_value, document_value in (("department", department, document_department),
                                            ("role_category", role, document_role),
                                            ("source_url", source_url, document_url)):
        if row_value and document_value and row_value != document_value:
            raise TeacherSyncError(f"{label}: contradictory row/document {key}")
    row_abbr = _scalar(raw.get("dept_abbr"), f"{label}.dept_abbr") or ""
    document_abbr = _scalar(document_scope.get("dept_abbr"), f"{label}.document.dept_abbr") or ""
    if row_abbr and document_abbr and row_abbr != document_abbr:
        raise TeacherSyncError(f"{label}: contradictory row/document dept_abbr")
    return department or document_department, role or document_role, source_url or document_url


def _reviewed_upstream_url_hold(hold: Any, *, raw: dict[str, Any], file: str, row: int,
                               field: str, value: str, source_url: str, profile_url: str = "") -> dict[str, Any]:
    """Omit only an explicitly reviewed exact upstream invalid URL, never repair it."""
    if not isinstance(hold, dict) or set(hold) != {"file", "row", "raw_digest", "field", "value", "source_url", "reason", "evidence"}:
        raise TeacherSyncError("Upstream URL hold requires exact source, field, value and reviewed evidence")
    if (hold["file"], hold["row"], hold["raw_digest"], hold["field"], hold["value"], hold["source_url"]) != (file, row, digest(raw), field, value, source_url):
        raise TeacherSyncError(f"{file}[{row}].{field}: stale upstream URL hold")
    if type(hold["row"]) is not int or not isinstance(hold["reason"], str) or not hold["reason"].strip():
        raise TeacherSyncError("Upstream URL hold requires an integer row and a review reason")
    validator = URLValidator(schemes=["http", "https"])
    try:
        validator(source_url)
    except ValidationError as error:
        raise TeacherSyncError("Upstream URL hold requires an absolute official source URL") from error
    parts = urlsplit(source_url)
    host = (parts.hostname or "").casefold()
    if parts.username is not None or parts.password is not None or not (host == "polyu.edu.hk" or host.endswith(".polyu.edu.hk")):
        raise TeacherSyncError("Upstream URL hold requires an official PolyU source without credentials")
    allowed_evidence_urls = {source_url}
    if profile_url:
        try:
            validator(profile_url)
        except ValidationError:
            pass
        else:
            parts = urlsplit(profile_url)
            host = (parts.hostname or "").casefold()
            if parts.username is None and parts.password is None and (host == "polyu.edu.hk" or host.endswith(".polyu.edu.hk")):
                allowed_evidence_urls.add(profile_url)
    evidence = hold["evidence"]
    if not isinstance(evidence, list) or not evidence:
        raise TeacherSyncError("Upstream URL hold requires attributable reviewed evidence")
    for item in evidence:
        if not isinstance(item, dict) or item.get("source_url") not in allowed_evidence_urls or item.get("reviewer_kind") not in {"agent_investigated", "user_confirmed"}:
            raise TeacherSyncError("Upstream URL hold evidence must name this official roster or exact personal profile and its review")
        excerpt = item.get("excerpt")
        if not isinstance(excerpt, str) or not excerpt.strip() or item.get("excerpt_sha256") != hashlib.sha256(excerpt.encode()).hexdigest():
            raise TeacherSyncError("Upstream URL hold evidence excerpt hash differs")
        try:
            observed = datetime.fromisoformat(item.get("observed_at", ""))
        except (TypeError, ValueError) as error:
            raise TeacherSyncError("Upstream URL hold requires a timezone-aware evidence timestamp") from error
        if observed.tzinfo is None or observed.utcoffset() is None:
            raise TeacherSyncError("Upstream URL hold requires a timezone-aware evidence timestamp")
    return {"reason_code": "reviewed_upstream_invalid_url_held", **hold}


EMPLOYMENT_EVENTS = frozenset({"departed", "transferred", "emeritus", "not_found"})
CURRENT_RELATIONS = frozenset({"active", "adjunct", "honorary", "emeritus", "none", "not_found", "unknown"})


def _lifecycle_claim(value: Any, *, axis: str, department: str, role_category: Any, label: str) -> dict[str, Any]:
    """Validate supplied evidence, never infer employment facts or fetch online.

    ``reviewed_evidence`` means the release supplies a review reason and usable
    scoped evidence. It does not mean software verified the claim's truth.
    """
    if value is None:
        return {"claim": None, "status": "pending", "pending_reasons": ["no_claim"]}
    if not isinstance(value, dict):
        raise TeacherSyncError(f"{label}: expected lifecycle object or null")
    if set(value) - {"version", "kind", "evidence", "review_reason"}:
        raise TeacherSyncError(f"{label}: unknown lifecycle claim fields")
    if type(value.get("version")) is not int or value["version"] != 1:
        raise TeacherSyncError(f"{label}.version: expected integer 1")
    allowed = EMPLOYMENT_EVENTS if axis == "employment_event" else CURRENT_RELATIONS
    kind = value.get("kind")
    if not isinstance(kind, str) or kind not in allowed:
        raise TeacherSyncError(f"{label}.kind: unsupported {axis}")
    reasons = []
    review_reason = value.get("review_reason")
    if review_reason is not None and not isinstance(review_reason, str):
        raise TeacherSyncError(f"{label}.review_reason: expected string or null")
    if not review_reason or not review_reason.strip():
        reasons.append("missing_review_reason")
    evidence = value.get("evidence", [])
    if not isinstance(evidence, list):
        raise TeacherSyncError(f"{label}.evidence: expected array")
    if not evidence:
        reasons.append("missing_evidence")
    expected_scope = {"department": department, "role_category": role_category}
    if not isinstance(role_category, str):
        raise TeacherSyncError(f"{label}: lifecycle scope requires a string source role_category")
    if not department.strip() or not role_category.strip():
        reasons.append("source_scope_incomplete")
    validator = URLValidator(schemes=["http", "https"])
    for index, item in enumerate(evidence):
        item_label = f"{label}.evidence[{index}]"
        if not isinstance(item, dict) or set(item) - {"source_url", "observed_at", "excerpt", "excerpt_sha256", "scope", "basis", "inventory_complete"}:
            raise TeacherSyncError(f"{item_label}: invalid evidence object fields")
        url = item.get("source_url")
        if not isinstance(url, str):
            raise TeacherSyncError(f"{item_label}.source_url: absolute official PolyU URL required")
        try:
            validator(url)
        except ValidationError as error:
            raise TeacherSyncError(f"{item_label}.source_url: invalid absolute URL") from error
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.username is not None or parts.password is not None or not (host == "polyu.edu.hk" or host.endswith(".polyu.edu.hk")):
            raise TeacherSyncError(f"{item_label}.source_url: official polyu.edu.hk host required")
        observed_at = item.get("observed_at")
        try:
            observed = datetime.fromisoformat(observed_at) if isinstance(observed_at, str) else None
        except ValueError as error:
            raise TeacherSyncError(f"{item_label}.observed_at: invalid ISO timestamp") from error
        if observed is None or observed.tzinfo is None or observed.utcoffset() is None:
            raise TeacherSyncError(f"{item_label}.observed_at: timezone-aware ISO timestamp required")
        excerpt = item.get("excerpt")
        if not isinstance(excerpt, str) or not excerpt.strip():
            raise TeacherSyncError(f"{item_label}.excerpt: nonempty exact source excerpt required")
        if item.get("excerpt_sha256") != hashlib.sha256(excerpt.encode()).hexdigest():
            raise TeacherSyncError(f"{item_label}.excerpt_sha256: excerpt hash mismatch")
        if item.get("scope") != expected_scope:
            raise TeacherSyncError(f"{item_label}.scope: must match this source department and role_category")
        basis = item.get("basis")
        if not isinstance(basis, str) or basis not in {"official_statement", "complete_roster_absence"}:
            raise TeacherSyncError(f"{item_label}.basis: unsupported evidence basis")
        if "inventory_complete" in item and type(item["inventory_complete"]) is not bool:
            raise TeacherSyncError(f"{item_label}.inventory_complete: expected boolean")
        if kind == "not_found":
            if basis != "complete_roster_absence":
                raise TeacherSyncError(f"{item_label}: not_found requires complete_roster_absence")
            complete = item.get("inventory_complete")
            if complete is not True:
                reasons.append("roster_inventory_not_complete")
        elif basis != "official_statement":
            raise TeacherSyncError(f"{item_label}: {kind} cannot be inferred from roster absence")
    return {"claim": value, "status": "pending" if reasons else "reviewed_evidence",
            "pending_reasons": sorted(set(reasons))}


def _external_id(kind: str, value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    if "://" not in value:
        return value
    parts = urlsplit(value)
    host = parts.netloc.lower()
    def official_host(domain: str) -> bool:
        return host == domain or host.endswith(f".{domain}")
    if kind == "orcid" and host in {"orcid.org", "www.orcid.org"}:
        return parts.path.strip("/")
    if kind == "scopus" and official_host("scopus.com"):
        return (parse_qs(parts.query).get("authorId") or [""])[0]
    if kind == "researcherid" and (official_host("webofscience.com") or official_host("researcherid.com")):
        return parts.path.strip("/").split("/")[-1]
    return ""


@dataclass(frozen=True)
class TeacherSourceRecord:
    source_key: str
    relation_key: str
    context_digest: str
    file: str
    row: int
    raw_digest: str
    name: str
    department: str
    email: str
    fields: dict[str, Any]
    identifiers: dict[str, str]
    presence: dict[str, str]
    conflicts: dict[str, list[Any]]
    observation: dict[str, Any]


@dataclass(frozen=True)
class TeacherSource:
    namespace: str
    release: str
    manifest_sha256: str
    files: tuple[dict[str, Any], ...]
    records: tuple[TeacherSourceRecord, ...]
    identity_decisions: dict[str, Any] = field(default_factory=dict)
    field_decisions: dict[str, Any] = field(default_factory=dict)
    compiled_database_identity: str | None = None
    historical_seed_files: tuple[dict[str, Any], ...] = ()
    historical_seed_records: dict[tuple[str, int], dict[str, Any]] = field(default_factory=dict)

    historical_course_files: tuple[dict[str, Any], ...] = ()
    historical_course_records: dict[tuple[str, int], dict[str, Any]] = field(default_factory=dict)

    def metadata(self) -> dict[str, Any]:
        return {"namespace": self.namespace, "release": self.release, "sha256": self.manifest_sha256,
                "files": list(self.files), "records": len(self.records)}


PROFILE_FIELDS = (
    "title", "avatar_url", "phone", "office", "office_hours", "website_name", "website_url",
    "profile_url", "scholars_hub_url", "biography", "research_interests",
    "academic_and_professional_experience", "professional_qualifications", "tags", "languages",
    "years_experience", "orcid_id", "orcid_url", "scopus_id", "scopus_url", "researcherid_id", "researcherid_url",
)


def normalize_teacher(raw: dict[str, Any], *, namespace: str, file: str, row: int,
                      document_scope: dict[str, Any] | None = None,
                      upstream_value_holds: dict[str, Any] | None = None) -> TeacherSourceRecord:
    label = f"{file}[{row}]"
    name = _scalar(raw.get("name"), f"{label}.name") or ""
    scope = document_scope or {}
    department, role_category, source_url = _source_scope(raw, scope, label)
    email = _scalar(raw.get("email"), f"{label}.email") or ""
    strong_email = email_identifier(email) if email else ""
    if not name:
        raise TeacherSyncError(f"{label}: name is required")
    fields: dict[str, Any] = {}
    presence: dict[str, str] = {}
    conflicts: dict[str, list[Any]] = {}

    def text_field(target: str, *values: tuple[str, Any]) -> None:
        candidates = []
        for source_name, value in values:
            converter = _text if target in {"biography", "research_interests", "academic_and_professional_experience", "professional_qualifications"} else _scalar
            converted = converter(value, f"{label}.{source_name}")
            presence[source_name] = _presence(value)
            presence.setdefault(target, presence[source_name])
            if converted and converted not in candidates:
                candidates.append(converted)
        if len(candidates) > 1:
            kind = target.removesuffix("_url")
            equivalent_external = kind in {"orcid", "scopus", "researcherid"} and len({_external_id(kind, v) for v in candidates}) == 1 and bool(_external_id(kind, candidates[0]))
            if target.endswith("_url") and (len({canonical_url(v) for v in candidates}) == 1 or equivalent_external):
                candidates = candidates[:1]
            else:
                conflicts[target] = candidates
        if candidates:
            fields[target] = candidates[0]

    aliases = {"avatar_url": ("avatar_url", "photo"), "office": ("office", "location")}
    for target in PROFILE_FIELDS:
        if target in {"tags", "languages", "years_experience", "academic_and_professional_experience", "website_name", "website_url"} or target.startswith(("orcid_", "scopus_", "researcherid_")):
            continue
        keys = aliases.get(target, (target,))
        supplied = tuple((key, raw[key]) for key in keys if key in raw)
        if supplied:
            text_field(target, *supplied)
    if "title" not in fields and "grade" in raw:
        text_field("title", ("grade", raw["grade"]))
    website = raw.get("website")
    if website is not None and not isinstance(website, dict):
        raise TeacherSyncError(f"{label}.website: expected object or null")
    for target, nested in (("website_name", "name"), ("website_url", "url")):
        values = []
        if target in raw:
            values.append((target, raw[target]))
        if website and nested in website:
            values.append((f"website.{nested}", website[nested]))
        if values:
            text_field(target, *values)
    for key in ("education", "academic_and_professional_experience"):
        presence[key] = _presence(raw[key]) if key in raw else "missing"
    education = _text(raw.get("education"), f"{label}.education") or ""
    experience = _text(raw.get("academic_and_professional_experience"), f"{label}.academic_and_professional_experience") or ""
    if education and experience:
        fields["academic_and_professional_experience"] = f"Education: {education}\n\nAcademic and Professional Experience: {experience}"
    elif education or experience:
        fields["academic_and_professional_experience"] = education or experience
    for target in ("tags", "languages"):
        if target in raw:
            value = raw[target]
            presence[target] = _presence(value)
            if value is not None and (not isinstance(value, list) or not all(isinstance(v, str) for v in value)):
                raise TeacherSyncError(f"{label}.{target}: expected string list or null")
            converted = list(dict.fromkeys(v.strip() for v in value if v.strip())) if value else []
            if converted:
                fields[target] = converted
    if "years_experience" in raw:
        value = raw["years_experience"]
        presence["years_experience"] = _presence(value)
        if value is not None:
            if type(value) is not int or value < 0:
                raise TeacherSyncError(f"{label}.years_experience: expected nonnegative integer or null")
            fields["years_experience"] = value
    for kind, flat_id, flat_url in (("orcid", "orcid_id", "orcid_url"), ("scopus", "scopus_author_id", "scopus_url"), ("researcherid", "researcher_id", "researcher_id_url")):
        nested = raw.get(kind)
        if nested is not None and not isinstance(nested, (dict, str)):
            raise TeacherSyncError(f"{label}.{kind}: expected object, string, or null")
        id_values = [(key, raw[key]) for key in sorted({flat_id, f"{kind}_id"}) if key in raw]
        url_values = [(key, raw[key]) for key in sorted({flat_url, f"{kind}_url"}) if key in raw]
        if isinstance(nested, dict):
            if "id" in nested: id_values.append((f"{kind}.id", nested["id"]))
            if "url" in nested: url_values.append((f"{kind}.url", nested["url"]))
        elif isinstance(nested, str) and nested:
            (url_values if "://" in nested else id_values).append((kind, nested))
        derived = []
        for key, value in url_values:
            converted = _scalar(value, f"{label}.{key}") or ""
            identifier = _external_id(kind, converted)
            if identifier: derived.append((f"{key}.derived_id", identifier))
        if id_values or derived: text_field(f"{kind}_id", *(id_values + derived))
        if url_values: text_field(f"{kind}_url", *url_values)

    # Validate URL shape without making any network request. Upstream 404 is not a parse error.
    validator = URLValidator(schemes=["http", "https"])
    holds = upstream_value_holds or {}
    validation_issues = []
    consumed_holds = set()
    for target, value in tuple(fields.items()):
        if target.endswith("_url"):
            try:
                validator(value)
            except ValidationError as error:
                if target not in holds:
                    raise TeacherSyncError(f"{label}.{target}: invalid absolute URL") from error
                if target in conflicts:
                    raise TeacherSyncError(f"{label}.{target}: upstream URL hold cannot discard conflicting source values") from error
                issue = _reviewed_upstream_url_hold(holds[target], raw=raw, file=file, row=row,
                                                    field=target, value=value, source_url=source_url,
                                                    profile_url=fields.get("profile_url", ""))
                if target == "website_url":
                    if "website_name" in conflicts:
                        raise TeacherSyncError(f"{label}.website_name: upstream URL hold cannot discard conflicting website labels") from error
                    # A label belongs to its URL. Holding the URL must not put a
                    # new label onto an unrelated retained or empty old URL.
                    issue["paired_fields_held"] = ["website_name"]
                    issue["paired_field_values"] = {"website_name": [fields["website_name"]] if "website_name" in fields else []}
                    issue["paired_source_values"] = {key: raw[key] for key in ("website", "website_name") if key in raw}
                    fields.pop("website_name", None)
                validation_issues.append(issue)
                consumed_holds.add(target)
                del fields[target]
                conflicts.pop(target, None)
    if set(holds) != consumed_holds:
        raise TeacherSyncError(f"{label}: upstream URL hold does not refer to an actual invalid URL candidate")
    profile = fields.get("profile_url", "")
    explicit = _scalar(raw.get("source_id"), f"{label}.source_id") or ""
    person_identifier = next((f"{kind}:{fields[f'{kind}_id']}" for kind in ("orcid", "scopus", "researcherid") if fields.get(f"{kind}_id")), "")
    # A source's profile_url may actually be a shared staff listing. Prefer the
    # row's explicit identity/email over that URL for the source binding key.
    relation = explicit or (f"email:{strong_email}" if strong_email else person_identifier) or (canonical_url(profile) if profile else f"{canonical_url(source_url) if source_url else file}#name={name_tokens(name)!r};department={department.casefold()}")
    context = {"department": department, "role_category": role_category}
    context_digest = digest(context)
    source_key = digest([namespace, relation, "profile", context_digest])
    observation_keys = ("name", "email", "department", "role_category", "role_categories", "title", "appointment_type", "appointment_category", "home_department", "source_url", "profile_url", "profile_status", "profile_verification_status", "refresh_provenance", "current_listing_excerpt", "official_listing_excerpt", "previous_appointments")
    observation = {key: raw[key] for key in observation_keys if key in raw}
    observation["source_file"] = file
    if scope:
        observation["source_document"] = scope
    observation.update(department=department, role_category=role_category, source_url=source_url)
    if email and not strong_email:
        validation_issues.append({"reason_code": "invalid_published_email_not_identity", "file": file, "row": row,
                                  "field": "email", "value": email, "raw_digest": digest(raw), "source_url": source_url})
    if profile and not personal_profile_identifier(profile):
        validation_issues.append({"reason_code": "profile_reference_not_automatic_identity", "file": file, "row": row,
                                  "field": "profile_url", "value": profile, "raw_digest": digest(raw), "source_url": source_url,
                                  "reason": "Keep this profile reference as a source field; it is not an official personal-page URL eligible to identify a historical UUID automatically."})
    if validation_issues:
        observation["validation_issues"] = validation_issues
    lifecycle = {}
    if "employment_event" in raw:
        presence["employment_event"] = _presence(raw["employment_event"])
        lifecycle["employment_event"] = _lifecycle_claim(raw["employment_event"], axis="employment_event", department=department,
                                                          role_category=role_category, label=f"{label}.employment_event")
    relation_keys = [key for key in ("current_relation", "current_PolyU_relation") if key in raw]
    for key in relation_keys:
        presence[key] = _presence(raw[key])
    if len(relation_keys) == 2 and raw[relation_keys[0]] != raw[relation_keys[1]]:
        raise TeacherSyncError(f"{label}: conflicting current_relation and current_PolyU_relation")
    if relation_keys:
        lifecycle["current_relation"] = _lifecycle_claim(raw[relation_keys[0]], axis="current_relation", department=department,
                                                          role_category=role_category, label=f"{label}.{relation_keys[0]}")
    if lifecycle:
        observation["lifecycle"] = {"version": 1, **lifecycle}
    identifiers = {"email": strong_email, "profile_url": personal_profile_identifier(profile)}
    identifiers.update({kind: fields.get(f"{kind}_id", "") for kind in ("orcid", "scopus", "researcherid")})
    for target in PROFILE_FIELDS:
        presence.setdefault(target, "value" if target in fields else "missing")
    return TeacherSourceRecord(source_key, relation, context_digest, file, row, digest(raw), name, department, email, fields, identifiers, presence, conflicts, observation)


REVIEW_FEATURES = frozenset({"review_target_bindings_v1", "review_before_value_v1", "review_legacy_seed_catalog21_v1", "review_legacy_course_person_v1", "review_legacy_seed_bilingual_role_v1", "review_legacy_seed_role_v1", "review_legacy_course_identity_continuity_v1", "review_official_identity_pdf_v1"})


def teacher_review_features(identities, fields):
    """Required compiled-input semantics; legacy holds and clears stay version 1."""
    decisions = list(identities.values())
    for values in fields.values():
        if not isinstance(values, dict):
            raise TeacherSyncError("Teacher field decisions must be objects")
        decisions.extend(values.values())
    features = set()
    for decision in decisions:
        if not isinstance(decision, dict):
            raise TeacherSyncError("Teacher review decisions must be objects")
        if "target_legacy_course" in decision:
            if (not isinstance(decision.get("legacy_course_state"), dict)
                    or not isinstance(decision.get("legacy_course_source_selectors"), list)
                    or any(k in decision for k in ("target_legacy_seed", "target_identifiers", "target_binding_refs"))):
                raise TeacherSyncError("Compiled course provenance requires its exclusive locator, state and selectors")
            features.add("review_legacy_course_person_v1")
            if decision["target_legacy_course"].get("proof", {}).get("kind") == "reviewed_official_identity_continuity_v1":
                features.add("review_legacy_course_identity_continuity_v1")
                if any(e.get("excerpt_kind") == "previously_verified_owned_PDF_fields_summary" for e in decision.get("evidence", []) if isinstance(e, dict)):
                    features.add("review_official_identity_pdf_v1")
        elif "legacy_course_state" in decision or "legacy_course_source_selectors" in decision:
            raise TeacherSyncError("Historical course state requires its explicit locator")
        if "target_legacy_seed" in decision:
            if not isinstance(decision.get("legacy_seed_state"), dict) or not isinstance(decision.get("legacy_source_selectors"), list):
                raise TeacherSyncError("Compiled historical seed decisions require frozen state and exact selectors")
            features.add("review_legacy_seed_catalog21_v1")
            if decision["target_legacy_seed"].get("proof", {}).get("kind") == "reviewed_official_bilingual_role_continuity_v1":
                features.add("review_legacy_seed_bilingual_role_v1")
            if decision["target_legacy_seed"].get("proof", {}).get("kind") == "reviewed_official_role_continuity_v1":
                features.add("review_legacy_seed_role_v1")
        elif "legacy_seed_state" in decision or "legacy_source_selectors" in decision:
            raise TeacherSyncError("Historical seed state requires an explicit locator")
        if "target_binding_refs" in decision:
            if not isinstance(decision.get("target_binding_state"), list) or not decision["target_binding_state"]:
                raise TeacherSyncError("Binding-located compiled decisions require frozen target binding state")
            features.add("review_target_bindings_v1")
        elif "target_binding_state" in decision:
            raise TeacherSyncError("Frozen target binding state requires explicit binding references")
        if "before_value" in decision and decision.get("retain") is not True and decision.get("clear") is not True:
            features.add("review_before_value_v1")
    return features


def load_teacher_source(path: Path | str) -> TeacherSource:
    path = Path(path).expanduser().absolute()
    try:
        path = safe_package_file(path.parent, path.name)
    except DepartmentEvidenceError as error:
        raise TeacherSyncError(str(error)) from error
    try:
        manifest_bytes = path.read_bytes()
        manifest = json.loads(manifest_bytes)
    except (OSError, ValueError) as error:
        raise TeacherSyncError(f"Unable to read teacher manifest {path}: {error}") from error
    if not isinstance(manifest, dict) or type(manifest.get("version")) is not int or manifest["version"] not in {1, 2}:
        raise TeacherSyncError("Teacher manifest version must be integer 1 or 2")
    namespace, release = manifest.get("namespace"), manifest.get("release")
    if not isinstance(namespace, str) or not namespace or len(namespace) > 64 or not isinstance(release, str) or not release:
        raise TeacherSyncError("Teacher manifest requires namespace and release")
    entries = manifest.get("files")
    if not isinstance(entries, list) or not entries:
        raise TeacherSyncError("Teacher manifest requires nonempty files")
    records, files, seen = [], [], set()
    holds = manifest.get("upstream_value_holds", [])
    if not isinstance(holds, list):
        raise TeacherSyncError("Teacher upstream_value_holds must be an array")
    holds_by_row = {}
    for hold in holds:
        if not isinstance(hold, dict) or not isinstance(hold.get("file"), str) or type(hold.get("row")) is not int or not isinstance(hold.get("field"), str):
            raise TeacherSyncError("Upstream URL hold requires file, integer row and field")
        key = hold["file"], hold["row"]
        if hold["field"] in holds_by_row.setdefault(key, {}):
            raise TeacherSyncError("Duplicate upstream URL hold")
        holds_by_row[key][hold["field"]] = hold
    consumed_rows = set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise TeacherSyncError("Manifest file entry requires path, sha256, records")
        relative = entry["path"]
        source_file = (path.parent / relative).resolve()
        if source_file == path or not source_file.is_relative_to(path.parent) or relative in seen:
            raise TeacherSyncError(f"Unsafe or duplicate manifest path: {relative}")
        seen.add(relative)
        try:
            content = source_file.read_bytes()
            source_document = json.loads(content)
        except (OSError, ValueError) as error:
            raise TeacherSyncError(f"Unable to read source {relative}: {error}") from error
        checksum = hashlib.sha256(content).hexdigest()
        if checksum != entry.get("sha256"):
            raise TeacherSyncError(f"SHA-256 mismatch: {relative}")
        source_records = source_document.get("teachers") if isinstance(source_document, dict) else source_document
        if not isinstance(source_records, list) or not all(isinstance(v, dict) for v in source_records):
            raise TeacherSyncError(f"{relative}: expected teachers array")
        if type(entry.get("records")) is not int or entry["records"] != len(source_records):
            raise TeacherSyncError(f"Record count mismatch: {relative}")
        files.append({"path": relative, "sha256": checksum, "records": len(source_records)})
        document_scope = {key: source_document[key] for key in DOCUMENT_SCOPE_FIELDS if key in source_document} if isinstance(source_document, dict) else {}
        for index, raw in enumerate(source_records):
            row_key = relative, index
            if row_key in holds_by_row:
                consumed_rows.add(row_key)
            records.append(normalize_teacher(raw, namespace=namespace, file=relative, row=index, document_scope=document_scope,
                                             upstream_value_holds=holds_by_row.get(row_key)))
    if set(holds_by_row) != consumed_rows:
        raise TeacherSyncError("Upstream URL hold refers to an absent source row")
    if type(manifest.get("total_records")) is not int or manifest["total_records"] != len(records):
        raise TeacherSyncError("Teacher manifest total_records mismatch")
    decisions = [manifest.get(key, {}) for key in ("identity_decisions", "field_decisions")]
    if not all(isinstance(value, dict) for value in decisions):
        raise TeacherSyncError("Teacher identity_decisions and field_decisions must be objects")
    compiled_target = manifest.get("compiled_for_database_identity")
    if compiled_target is not None and (not isinstance(compiled_target, str) or not compiled_target.strip()):
        raise TeacherSyncError("compiled_for_database_identity must be a nonempty string")
    features = teacher_review_features(*decisions)
    declared_features = manifest.get("required_features", [])
    if manifest["version"] == 1:
        if features or "required_features" in manifest:
            raise TeacherSyncError("New teacher review semantics require target-bound manifest version 2")
    elif (compiled_target is None or not isinstance(declared_features, list) or not declared_features
          or any(not isinstance(feature, str) for feature in declared_features)
          or declared_features != sorted(features) or set(declared_features) - REVIEW_FEATURES):
        raise TeacherSyncError("Teacher manifest version 2 requires a target and exact supported review features")
    from teachers.services.teacher_legacy_seed import FEATURE, load_historical_seed_files, validate_legacy_holds
    historical_files, historical_records = load_historical_seed_files(
        manifest.get("historical_seed_files", []), path.parent,
        reserved_paths=(path.name, *(entry["path"] for entry in files)),
    )
    if bool(historical_files) != (FEATURE in features):
        raise TeacherSyncError("Historical seed inventory requires its explicit compiled feature and decisions")
    from teachers.services.teacher_legacy_course import FEATURE as COURSE_FEATURE, load_historical_course_files, course_attachment_inputs
    course_files, course_records = load_historical_course_files(manifest.get("historical_course_files", []), path.parent,
        reserved_paths=(path.name, *(entry["path"] for entry in files), *(entry["path"] for entry in historical_files)))
    course_paths = tuple(course_attachment_inputs(course_files))
    if bool(course_files) != (COURSE_FEATURE in features):
        raise TeacherSyncError("Historical course inventory requires its explicit compiled feature")
    validate_legacy_holds(*decisions, locator_key="target_legacy_course")
    validate_legacy_holds(*decisions)
    try:
        # Loading for dry-run/apply verifies the same bodies the compiler sealed.
        # Historical excerpt-only decisions still need no body inventory.
        body_inputs, _ = collect_body_evidence_inputs(
            decisions, path.parent,
            reserved_paths=(path.name, *(entry["path"] for entry in files), *(entry["path"] for entry in historical_files), *course_paths),
            inventory=manifest.get("evidence_body_files", []),
        )
        collect_receipt_evidence_inputs(
            decisions, path.parent, body_inputs=body_inputs,
            reserved_paths=(path.name, *(entry["path"] for entry in files), *(entry["path"] for entry in historical_files), *course_paths),
            inventory=manifest.get("evidence_receipt_files", []),
        )
    except DepartmentEvidenceError as error:
        raise TeacherSyncError(str(error)) from error
    return TeacherSource(namespace, release, hashlib.sha256(manifest_bytes).hexdigest(), tuple(files), tuple(records), *decisions, compiled_target, historical_files, historical_records, course_files, course_records)
