"""Finite reviewed old-seed locators, never a fuzzy matcher or profile writer.

The 21 old catalogue values select a preserved row. They are not 21 independent
identity facts: a reviewed official resource continuity proof is also required.
"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import parse_qs, unquote, urlsplit

from teachers.services.teacher_department_evidence import DepartmentEvidenceError, SUMMARY_EXCERPT_KIND, safe_package_file
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, canonical_url, digest, email_identifier, name_tokens, personal_profile_identifier, _external_id

FEATURE = "review_legacy_seed_catalog21_v1"
BILINGUAL_FEATURE = "review_legacy_seed_bilingual_role_v1"
BILINGUAL_PROOF = "reviewed_official_bilingual_role_continuity_v1"
ROLE_FEATURE = "review_legacy_seed_role_v1"
ROLE_PROOF = "reviewed_official_role_continuity_v1"
NORMALIZER = "teachers_0002_catalog21_v1"
CATALOG_FIELDS = (
    "name", "title", "department", "avatar_url", "email", "phone", "office",
    "website_name", "website_url", "profile_url", "scholars_hub_url", "biography",
    "research_interests", "academic_and_professional_experience", "professional_qualifications",
    "orcid_id", "orcid_url", "scopus_id", "scopus_url", "researcherid_id", "researcherid_url",
)
IDENTIFIERS = frozenset({"email", "profile_url", "orcid", "scopus", "researcherid"})


def normalize_legacy_seed(raw):
    """The pure 0002 catalogue projection; historical truncation is lookup only."""
    if not isinstance(raw, dict):
        raise TeacherSyncError("Historical seed row must be an object.")
    def text(key, record=raw):
        value = record.get(key) or ""
        if not isinstance(value, str):
            raise TeacherSyncError(f"Historical seed {key} is not a legacy string.")
        return value.strip()
    values = {key: text(key) for key in (
        "name", "title", "email", "phone", "profile_url", "scholars_hub_url",
        "biography", "research_interests", "professional_qualifications",
    )}
    values.update(department=text("dept_name"),
                  avatar_url=text("photo" if raw.get("photo") else "avatar_url"),
                  office=text("office" if raw.get("office") else "location"))
    values["title"] = values["title"] or text("grade")
    for nested, fields in (("website", ("name", "url")), ("orcid", ("id", "url")),
                           ("scopus", ("id", "url")), ("researcherid", ("id", "url"))):
        record = raw.get(nested) or {}
        for field in fields:
            values[f"{nested}_{field}"] = text(field, record) if isinstance(record, dict) else ""
    education, experience = text("education"), text("academic_and_professional_experience")
    values["academic_and_professional_experience"] = (
        f"Education: {education}\n\nAcademic and Professional Experience: {experience}"
        if education and experience else education or experience
    )
    limits = {"name": 100, "title": 300, "department": 200, "avatar_url": 200,
              "website_name": 200, "website_url": 200, "office": 200, "email": 254, "phone": 50,
              "profile_url": 200, "scholars_hub_url": 200,
              **{f"{kind}_{field}": 100 if field == "id" else 200
                 for kind in ("orcid", "scopus", "researcherid") for field in ("id", "url")}}
    return {field: values[field][:limits[field]] if field in limits else values[field] for field in CATALOG_FIELDS}


def load_historical_seed_files(entries, root, *, reserved_paths=()):
    """Read separately inventoried historical attachments, never modern records."""
    if not isinstance(entries, list):
        raise TeacherSyncError("historical_seed_files must be an explicit array.")
    seen, files, records = set(reserved_paths), [], {}
    folded_paths = [name.casefold() for name in reserved_paths]
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) != {"path", "sha256", "records", "commit"}
                or not isinstance(entry["path"], str) or entry["path"] in seen
                or re.fullmatch(r"[0-9a-f]{64}", str(entry["sha256"])) is None
                or re.fullmatch(r"[0-9a-f]{40}", str(entry["commit"])) is None
                or type(entry["records"]) is not int or entry["records"] <= 0):
            raise TeacherSyncError("Historical seed inventory requires unique path, SHA-256, count and full commit provenance.")
        folded = entry["path"].casefold()
        if any(folded == other or folded.startswith(other + "/") or other.startswith(folded + "/") for other in folded_paths):
            raise TeacherSyncError("Historical seed attachment path collides with another package file.")
        folded_paths.append(folded)
        try:
            path = safe_package_file(root, entry["path"])
            content = path.read_bytes()
            document = json.loads(content)
        except (DepartmentEvidenceError, OSError, ValueError) as error:
            raise TeacherSyncError(f"Cannot read historical seed attachment: {error}") from error
        if hashlib.sha256(content).hexdigest() != entry["sha256"]:
            raise TeacherSyncError("Historical seed attachment hash differs.")
        rows = document.get("teachers") if isinstance(document, dict) else None
        if not isinstance(rows, list) or len(rows) != entry["records"] or not all(isinstance(row, dict) for row in rows):
            raise TeacherSyncError("Historical seed attachment requires the exact teachers array and count.")
        seen.add(entry["path"])
        files.append(dict(entry))
        records.update({(entry["path"], index): row for index, row in enumerate(rows)})
    return tuple(files), records


def _resource(value):
    if not isinstance(value, str):
        raise TeacherSyncError("Legacy resource continuity requires absolute official URLs.")
    parts = urlsplit(value)
    host = (parts.hostname or "").casefold()
    path = unquote(parts.path).casefold().rstrip("/")
    if (parts.scheme not in {"http", "https"} or not (host == "polyu.edu.hk" or host.endswith(".polyu.edu.hk"))
            or parts.username is not None or parts.password is not None or not path
            or any(word in path for word in ("placeholder", "default", "anonymous", "no-photo", "noimage", "logo"))):
        raise TeacherSyncError("Legacy proof requires a named official resource, not a shared/default image.")
    return host + path


def legacy_descriptor(decision, records):
    locator = decision.get("target_legacy_seed")
    if (not isinstance(locator, dict) or set(locator) != {"file", "row", "raw_digest", "normalizer", "corroborating_identifiers", "proof"}
            or not isinstance(locator["file"], str) or type(locator["row"]) is not int or locator["row"] < 0
            or locator["normalizer"] != NORMALIZER):
        raise TeacherSyncError("Invalid explicit historical seed locator.")
    if any(key in decision for key in ("target_identifiers", "target_binding_refs", "identifier_owner_contexts", "target_binding_state")):
        raise TeacherSyncError("Historical seed selectors cannot be mixed with ordinary target selectors.")
    raw = records.get((locator["file"], locator["row"]))
    if raw is None or locator["raw_digest"] != digest(raw):
        raise TeacherSyncError("Historical seed row or raw digest differs.")
    projection = normalize_legacy_seed(raw)
    if isinstance(locator["proof"], dict) and locator["proof"].get("kind") == ROLE_PROOF:
        _role_descriptor(decision, raw, projection)
        return locator, projection, None
    if isinstance(locator["proof"], dict) and locator["proof"].get("kind") == BILINGUAL_PROOF:
        _bilingual_descriptor(decision, raw, projection)
        return locator, projection, None
    # A bounded first mode: no old strong identifier may be discarded, and bare
    # name/department records need an independently reviewed future locator.
    if (any(projection[field] for field in ("email", "profile_url", "orcid_id", "scopus_id", "researcherid_id", "orcid_url", "scopus_url", "researcherid_url"))
            or not all(projection[field] for field in ("name", "department", "avatar_url"))):
        raise TeacherSyncError("Historical seed mode requires empty old strong identifiers and nonempty name, unit and resource.")
    if decision.get("expected_existing_context") != {field: projection[field] for field in ("name", "email", "department")}:
        raise TeacherSyncError("Historical seed requires its complete exact existing context.")
    proof = locator["proof"]
    if (not isinstance(proof, dict) or set(proof) != {"kind", "legacy_resource_url", "source_resource_url", "identity_reason"}
            or proof["kind"] != "reviewed_official_resource_continuity_v1"
            or not isinstance(proof["identity_reason"], str) or not proof["identity_reason"].strip()):
        raise TeacherSyncError("Historical seed requires a concrete reviewed official resource continuity proof.")
    old_resource = (raw.get("photo") or raw.get("avatar_url") or "").strip()
    if proof["legacy_resource_url"] != old_resource or _resource(old_resource) != _resource(proof["source_resource_url"]):
        raise TeacherSyncError("Historical and current reviewed resources disagree.")
    if not any(isinstance(item, dict) and item.get("body_file") and item.get("body_sha256")
               and item.get("reviewer_kind") in {"agent_investigated", "user_confirmed"} for item in decision.get("evidence", [])):
        raise TeacherSyncError("Historical seed proof requires a retained, explicitly reviewed official evidence body.")
    validate_corroborating_identifiers(locator["corroborating_identifiers"])
    return locator, projection, _resource(old_resource)


def validate_corroborating_identifiers(corroborating):
    if (not isinstance(corroborating, dict) or set(corroborating) - IDENTIFIERS
            or any(not isinstance(v, str) or not v.strip() or v != v.strip() for v in corroborating.values())):
        raise TeacherSyncError("Historical corroborating identifiers must be explicit normalized supported identifiers.")
    external_shapes = {"orcid": r"[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9X]",
                       "scopus": r"[1-9][0-9]{0,99}",
                       "researcherid": r"[A-Z]+-[0-9]{4}-[0-9]{4}"}
    for kind, value in corroborating.items():
        if kind in external_shapes and (not _external_id(kind, value) or _external_id(kind, value) != value
                or len(value) > 100 or re.fullmatch(external_shapes[kind], value) is None):
            raise TeacherSyncError("Historical corroborating external ID must be a canonical bare identifier, not a URL or alias.")
        if kind == "email" and (not email_identifier(value) or email_identifier(value) != value):
            raise TeacherSyncError("Historical corroborating email must be a normalized valid identifier.")
        if kind == "profile_url":
            parts = urlsplit(value)
            if (canonical_url(value) != value or parts.scheme not in {"http", "https"} or not parts.netloc
                    or parts.username is not None or parts.password is not None):
                raise TeacherSyncError("Historical corroborating profile URL must be canonical and absolute without credentials.")


def resolve_legacy_seed(decision, *, records, teachers, source_records, owners, bindings, cache=None):
    """Resolve and independently guard owners; ordinary reviewed overrides cannot bypass this."""
    # Repeated 22 holds use the same proof. Cache only inside one fresh read;
    # never carry a resolved owner across compilation, preview, or apply.
    cache_key = digest({key: decision[key] for key in (
        "target_legacy_seed", "expected_existing_context", "source_selectors", "legacy_source_selectors",
        "legacy_seed_state", "evidence", "target_identifiers", "target_binding_refs",
        "identifier_owner_contexts", "target_binding_state") if key in decision})
    if cache is not None and cache_key in cache:
        return cache[cache_key]
    locator, projection, resource = legacy_descriptor(decision, records)
    candidates = [teacher_id for teacher_id, teacher in teachers.items()
                  if all(getattr(teacher, field) == value for field, value in projection.items())]
    if len(candidates) != 1:
        raise TeacherSyncError("Historical seed catalogue projection is absent, changed or not unique.")
    teacher_id = candidates[0]
    selectors = decision.get("legacy_source_selectors", decision.get("source_selectors"))
    if not isinstance(selectors, list) or not selectors:
        raise TeacherSyncError("Historical seed requires exact source selectors.")
    bilingual = locator["proof"]["kind"] == BILINGUAL_PROOF
    role = locator["proof"]["kind"] == ROLE_PROOF
    selected = []
    indexed = {(record.file, record.row): record for record in source_records}
    for selector in selectors:
        record = indexed.get((selector.get("file"), selector.get("row"))) if isinstance(selector, dict) else None
        expected = {"file": record.file, "row": record.row, "source_key": record.source_key,
                    "raw_digest": record.raw_digest, "name": record.name, "department": record.department} if record else None
        if selector != expected:
            raise TeacherSyncError("Historical source selector is stale or incomplete.")
        if not (bilingual or role) and name_tokens(record.name) != name_tokens(projection["name"]):
            raise TeacherSyncError("Historical resource proof cannot override different person name tokens.")
        if not (bilingual or role) and (record.fields.get("avatar_url") != locator["proof"]["source_resource_url"] or "avatar_url" in record.conflicts):
            raise TeacherSyncError("Historical resource proof does not describe the selected current source.")
        if any(field in record.conflicts for field in ("orcid_id", "scopus_id", "researcherid_id", "profile_url")):
            raise TeacherSyncError("Historical source has conflicting person identifiers.")
        selected.append(record)
    if len({(r.file, r.row) for r in selected}) != len(selected):
        raise TeacherSyncError("Duplicate historical source selector.")
    if role:
        state = _role_state(decision, projection, teacher_id, selected, records, teachers, source_records, owners, bindings)
        if "legacy_seed_state" in decision and decision["legacy_seed_state"] != state:
            raise TeacherSyncError("Historical role candidate state changed since compilation; review again.")
        if cache is not None:
            cache[cache_key] = (teacher_id, state)
        return teacher_id, state
    if bilingual:
        state = _bilingual_state(decision, projection, teacher_id, selected, records, teachers, source_records, owners, bindings)
        if "legacy_seed_state" in decision and decision["legacy_seed_state"] != state:
            raise TeacherSyncError("Historical bilingual candidate state changed since compilation; review again.")
        if cache is not None:
            cache[cache_key] = (teacher_id, state)
        return teacher_id, state
    # Shared resources are a veto, never a positive global identifier rule.
    for other_id, teacher in teachers.items():
        if other_id != teacher_id and teacher.avatar_url:
            try:
                shared = _resource(teacher.avatar_url) == resource
            except TeacherSyncError:
                shared = False
            if shared:
                raise TeacherSyncError("Historical resource is shared by another existing teacher.")
    names = {name_tokens(record.name) for record in source_records
             if any(_safe_resource(candidate) == resource for candidate in record.conflicts.get(
                 "avatar_url", [record.fields["avatar_url"]] if record.fields.get("avatar_url") else []))}
    if names != {name_tokens(projection["name"])}:
        raise TeacherSyncError("Historical resource has conflicting published person owners.")
    owner_state = reviewed_identifier_owners(teacher_id, projection["name"], selected, source_records,
                                             owners, bindings, locator["corroborating_identifiers"])
    state = {"projection": projection, "resource": resource, "identifier_owners": owner_state}
    if "legacy_seed_state" in decision and decision["legacy_seed_state"] != state:
        raise TeacherSyncError("Historical seed owner state changed since compilation; review again.")
    if cache is not None:
        cache[cache_key] = (teacher_id, state)
    return teacher_id, state


def reviewed_identifier_owners(teacher_id, person_name, selected, source_records, owners, bindings, corroborating, *, reviewed_selectors=None, evidence_identifiers=()):
    keys = set(corroborating.items()) | set(evidence_identifiers)
    for record in selected:
        keys.update((kind, value) for kind, value in record.identifiers.items() if value)
        if record.fields.get("profile_url"):
            keys.add(("profile_url", canonical_url(record.fields["profile_url"])))
        for binding in bindings:
            if (binding.relation_key, binding.context_digest) == (record.relation_key, record.context_digest) and str(binding.teacher_id) != teacher_id:
                raise TeacherSyncError("Historical source binding points to another teacher.")
    # Callers supply only this source namespace's profile bindings. A personal
    # page cannot acquire another owner by changing affiliation context. Shared
    # roster URLs are deliberately excluded; existing own contexts remain valid
    # after apply. Recheck on every plan, including inside the identity table lock.
    profiles = {personal_profile_identifier(value) for kind, value in keys if kind == "profile_url"} - {""}
    for binding in bindings:
        if profiles and str(binding.teacher_id) != teacher_id and personal_profile_identifier(binding.relation_key) in profiles:
            raise TeacherSyncError("Historical personal profile binding has another teacher in a different context.")
    for kind, value in keys:
        if set(owners.get((kind, value), ())) - {teacher_id}:
            raise TeacherSyncError("Historical source or corroborating identifier has another existing owner.")
        published = {digest(_source_selector(record)) if reviewed_selectors is not None else name_tokens(record.name) for record in source_records
                     if record.identifiers.get(kind) == value
                     or kind in {"orcid", "scopus", "researcherid"} and value in record.conflicts.get(f"{kind}_id", [])
                     or kind == "profile_url" and any(canonical_url(candidate) == value
                        for candidate in record.conflicts.get("profile_url", [record.fields["profile_url"]] if record.fields.get("profile_url") else []))}
        if published - (reviewed_selectors if reviewed_selectors is not None else {name_tokens(person_name)}):
            raise TeacherSyncError("Historical source or corroborating identifier has conflicting published owners.")
    return [{"kind": kind, "value": value, "teacher_ids": sorted(owners.get((kind, value), ()))}
            for kind, value in sorted(keys)]



def _source_selector(record):
    return {field: getattr(record, field) for field in ("file", "row", "source_key", "raw_digest", "name", "department")}


def _bilingual_descriptor(decision, raw, projection):
    """Validate an explicit reviewed claim, not DOM ownership or translation truth."""
    locator = decision["target_legacy_seed"]; proof = locator["proof"]
    keys = {"kind", "english_name", "chinese_name", "chinese_suffix", "legacy_grade", "source_context",
            "owned_evidence_indices", "explained_source_selectors", "identity_reason"}
    if (set(proof) != keys or any(not isinstance(proof[k], str) or not proof[k].strip()
            for k in ("english_name", "chinese_name", "legacy_grade", "identity_reason"))
            or not isinstance(proof["chinese_suffix"], str) or proof["chinese_suffix"] not in {"教授", "先生", "女士", "博士"}
            or re.fullmatch(r"[\u3400-\u9fff]+", proof["chinese_name"]) is None
            or not name_tokens(proof["english_name"])
            or any(not token.isascii() for token in name_tokens(proof["english_name"]))):
        raise TeacherSyncError("Bilingual proof requires explicit complete names, original grade and a concrete reason.")
    if (any(projection[field] for field in ("email", "profile_url", "orcid_id", "scopus_id", "researcherid_id", "orcid_url", "scopus_url", "researcherid_url"))
            or not projection["department"] or projection["name"] != proof["english_name"] + " " + proof["chinese_name"] + proof["chinese_suffix"]
            or not isinstance(raw.get("grade"), str) or raw["grade"] != proof["legacy_grade"]
            or decision.get("expected_existing_context") != {k:projection[k] for k in ("name", "email", "department")}):
        raise TeacherSyncError("Bilingual proof differs from the exact old name, grade or empty-identifier context.")
    context = proof["source_context"]; indices = proof["owned_evidence_indices"]; evidence = decision.get("evidence", [])
    if (not isinstance(context, dict) or set(context) != {"department", "role_category", "source_url"}
            or any(not isinstance(v, str) or not v.strip() for v in context.values())
            or not isinstance(indices, list) or len(indices) != 2 or any(type(i) is not int or i < 0 or i >= len(evidence) for i in indices)
            or len(set(indices)) != 2 or not isinstance(proof["explained_source_selectors"], list)
            or not proof["explained_source_selectors"]):
        raise TeacherSyncError("Bilingual proof requires two owned entries and exact explained source contexts.")
    entries = [evidence[i] for i in indices]
    if not all(isinstance(entry, dict) for entry in entries):
        raise TeacherSyncError("Bilingual owned evidence entries must be objects.")
    for language, entry in zip(("en", "tc"), entries, strict=True):
        fields = entry.get("owned_fields", {})
        if (entry.get("excerpt_kind") != SUMMARY_EXCERPT_KIND or entry.get("owned_scope") != "single_person_entry"
                or not isinstance(entry.get("owner_locator"), str) or not entry["owner_locator"].strip()
                or not isinstance(fields, dict) or set(fields) != {"name", "title", "grade"}
                or not isinstance(fields["name"], str) or not fields["name"].strip()
                or any(not isinstance(fields[k], list) or any(not isinstance(v, str) or not v.strip() for v in fields[k]) for k in ("title", "grade"))
                or entry.get("reviewer_kind") not in {"agent_investigated", "user_confirmed"}
                or any(not entry.get(k) for k in ("body_file", "receipt_file"))
                or any(re.fullmatch(r"[0-9a-f]{64}", str(entry.get(k))) is None for k in ("body_sha256", "receipt_sha256"))
                or entry.get("excerpt") != " ".join([fields["name"], *fields["title"], *fields["grade"]])):
            raise TeacherSyncError("Bilingual evidence must explicitly attest one owned entry, with body/receipt and exact field summary.")
        if parse_qs(urlsplit(entry.get("source_url", "")).query) != {"sc_lang": [language]}:
            raise TeacherSyncError("Bilingual evidence requires the exact official EN/TC language views.")
    en, tc = entries; a,b = (urlsplit(e["source_url"]) for e in entries)
    chinese_full = proof["chinese_name"] + proof["chinese_suffix"]
    tc_name = tc["owned_fields"]["name"]
    bilingual_name = (tc_name.startswith(chinese_full + " (") and tc_name.endswith(")")
                      and name_tokens(tc_name[len(chinese_full)+2:-1]) == name_tokens(proof["english_name"]))
    if (a.scheme not in {"http", "https"} or a.username is not None or a.password is not None
            or not ((a.hostname or "").casefold() == "polyu.edu.hk" or (a.hostname or "").casefold().endswith(".polyu.edu.hk"))
            or (a.scheme,a.netloc,a.path) != (b.scheme,b.netloc,b.path) or a.fragment or b.fragment
            or en["owner_locator"] != tc["owner_locator"]
            or en["source_url"] != context["source_url"] or en["owned_fields"]["name"] != proof["english_name"]
            or en["owned_fields"]["grade"] != [proof["legacy_grade"]]
            or en["owned_fields"]["title"] != ([raw["title"].strip()] if raw.get("title") else [])
            or not (tc_name == chinese_full or bilingual_name)):
        raise TeacherSyncError("Bilingual owned names, original grade/title or paired official page differ.")
    validate_corroborating_identifiers(locator["corroborating_identifiers"])


def _bilingual_state(decision, projection, teacher_id, selected, records, teachers, source_records, owners, bindings):
    locator = decision["target_legacy_seed"]; proof = locator["proof"]
    if (len(selected) != 1 or selected[0].name != proof["english_name"]
            or {k:selected[0].observation.get(k) for k in proof["source_context"]} != proof["source_context"]):
        raise TeacherSyncError("Bilingual proof permits only its one explicitly adopted source context.")
    latin = set(name_tokens(proof["english_name"]))
    def collision(name):
        return isinstance(name, str) and (latin <= set(name_tokens(name)) or proof["chinese_name"] in name)
    if {uid for uid,t in teachers.items() if collision(t.name)} != {teacher_id}:
        raise TeacherSyncError("Bilingual name veto found another current Teacher candidate.")
    # Only attached historical files are available here; full old-population
    # research is an offline review obligation, never an implied runtime scan.
    if {key for key,row in records.items() if collision(row.get("name"))} != {(locator["file"],locator["row"])}:
        raise TeacherSyncError("Bilingual name veto found another attached historical candidate.")
    candidates = [r for r in source_records if collision(r.name)]
    actual = sorted((_source_selector(r) for r in candidates), key=digest)
    declared = proof["explained_source_selectors"]
    if (any(not isinstance(s,dict) or set(s) != set(_source_selector(selected[0])) for s in declared)
            or sorted(declared,key=digest) != actual):
        raise TeacherSyncError("Bilingual published candidates contain unexplained or stale source selectors.")
    for record in candidates:
        if any(k in record.conflicts for k in ("orcid_id","scopus_id","researcherid_id","profile_url")):
            raise TeacherSyncError("Bilingual explained source has conflicting person identifiers.")
    owner_state = reviewed_identifier_owners(teacher_id, proof["english_name"], candidates, source_records,
        owners, bindings, locator["corroborating_identifiers"], reviewed_selectors={digest(s) for s in actual})
    # Own bindings may appear after apply. Every plan rechecks their actual owner;
    # the permitted owner, not transient binding UUIDs/times, is the stable guard.
    contexts = [{"selector":_source_selector(r), "relation_key":r.relation_key, "context_digest":r.context_digest,
                 "observation_digest":digest(r.observation), "identifiers":r.identifiers,
                 "permitted_binding_owner":teacher_id} for r in candidates]
    return {"projection":projection, "proof_kind":BILINGUAL_PROOF, "proof_sha256":digest(proof),
            "owned_evidence_sha256":digest([decision["evidence"][i] for i in proof["owned_evidence_indices"]]),
            "explained_source_contexts":sorted(contexts,key=digest), "identifier_owners":owner_state}


def _role_name_parts(value, chinese):
    """Exact Chinese core and bounded honorifics, never an initials expander."""
    if not isinstance(value, str) or not value.strip():
        raise TeacherSyncError("Role continuity requires complete owned names.")
    cjk = re.findall(r"[\u3400-\u9fff]+", value)
    if cjk and (not chinese or len(cjk) != 1 or cjk[0] not in {chinese + s for s in ("", "教授", "先生", "女士", "博士")}):
        raise TeacherSyncError("Role continuity Chinese name or suffix differs.")
    latin = name_tokens(value.replace(cjk[0], " ") if cjk else value)
    if any(not token.isascii() for token in latin):
        raise TeacherSyncError("Role continuity requires explicit Latin name tokens.")
    return latin, bool(cjk)


def _reviewed_owned_fields(entry):
    """Common typed summary and provenance; never proof of factual ownership."""
    fields = entry.get("owned_fields", {}) if isinstance(entry, dict) else {}
    if (not isinstance(entry, dict)
            or not isinstance(entry.get("owner_locator"), str) or not entry["owner_locator"].strip()
            or not isinstance(fields, dict) or set(fields) != {"name", "title", "grade", "desc"}
            or not isinstance(fields["name"], str) or not fields["name"].strip()
            or any(not isinstance(fields[k], list) or any(not isinstance(v, str) or not v.strip() for v in fields[k]) for k in ("title", "grade", "desc"))
            or entry.get("reviewer_kind") not in {"agent_investigated", "user_confirmed"}
            or any(not isinstance(entry.get(k), str) or not entry[k] for k in ("body_file", "receipt_file"))
            or any(re.fullmatch(r"[0-9a-f]{64}", str(entry.get(k))) is None for k in ("body_sha256", "receipt_sha256"))
            or entry.get("excerpt") != " ".join([fields["name"], *fields["title"], *fields["grade"], *fields["desc"]])):
        raise TeacherSyncError("Role evidence requires one owned entry and an exact reviewed field summary.")
    return fields


def _role_owned_entry(entry):
    """The historical role/bilingual mode remains DOM-only."""
    if not isinstance(entry, dict) or entry.get("excerpt_kind") != SUMMARY_EXCERPT_KIND or entry.get("owned_scope") != "single_person_entry":
        raise TeacherSyncError("Role evidence requires one owned DOM entry.")
    return _reviewed_owned_fields(entry)


def _role_descriptor(decision, raw, projection):
    proof = decision["target_legacy_seed"]["proof"]
    keys = {"kind", "english_name", "chinese_name", "chinese_suffix", "english_aliases", "legacy_role_fields",
            "role_witnesses", "source_contexts", "explained_source_selectors", "identity_reason"}
    if (set(proof) != keys or any(not isinstance(proof[k], str) or not proof[k].strip() for k in ("english_name", "identity_reason"))
            or not isinstance(proof["chinese_name"], str) or (proof["chinese_name"] and re.fullmatch(r"[\u3400-\u9fff]+", proof["chinese_name"]) is None)
            or not isinstance(proof["chinese_suffix"], str) or proof["chinese_suffix"] not in {"", "教授", "先生", "女士", "博士"}
            or (not proof["chinese_name"] and proof["chinese_suffix"])):
        raise TeacherSyncError("Role proof requires explicit full names, optional complete Chinese name and reason.")
    english, has_chinese = _role_name_parts(proof["english_name"], "")
    expected_name = proof["english_name"] + (" " + proof["chinese_name"] + proof["chinese_suffix"] if proof["chinese_name"] else "")
    legacy = proof["legacy_role_fields"]
    if (not english or has_chinese or projection["name"] != expected_name or not projection["department"]
            or any(projection[k] for k in ("email", "profile_url", "orcid_id", "scopus_id", "researcherid_id", "orcid_url", "scopus_url", "researcherid_url"))
            or not isinstance(legacy, dict) or set(legacy) != {"title", "grade"}
            or any(not isinstance(legacy[k], str) or legacy[k] != raw.get(k, "") for k in legacy)
            or decision.get("expected_existing_context") != {k: projection[k] for k in ("name", "email", "department")}):
        raise TeacherSyncError("Role proof differs from exact old name, title/grade or empty-identifier context.")
    contexts, evidence = proof["source_contexts"], decision.get("evidence", [])
    if (not isinstance(contexts, list) or not contexts or not isinstance(evidence, list)
            or not isinstance(proof["role_witnesses"], list) or not proof["role_witnesses"]
            or not isinstance(proof["explained_source_selectors"], list) or not proof["explained_source_selectors"]):
        raise TeacherSyncError("Role proof requires explicit contexts, role witnesses and complete published candidates.")
    owned, context_indices = {}, []
    for context in contexts:
        if (not isinstance(context, dict) or set(context) != {"selector", "observation", "owned_evidence_indices", "affiliation"}
                or not isinstance(context["selector"], dict) or set(context["selector"]) != {"file", "row", "source_key", "raw_digest", "name", "department"}
                or type(context["selector"].get("row")) is not int or context["selector"]["row"] < 0
                or any(not isinstance(v, str) or not v for k, v in context["selector"].items() if k != "row")
                or not isinstance(context["observation"], dict) or set(context["observation"]) != {"department", "role_category", "source_url"}
                or any(not isinstance(v, str) or not v.strip() for v in context["observation"].values())):
            raise TeacherSyncError("Role context requires exact selector and original observation context.")
        indices = context["owned_evidence_indices"]
        if (not isinstance(indices, list) or not 1 <= len(indices) <= 2 or any(type(i) is not int or not 0 <= i < len(evidence) for i in indices)
                or len(set(indices)) != len(indices)):
            raise TeacherSyncError("Every adopted role context requires its own one or two owned entries.")
        context_indices.append(set(indices))
        reference = urlsplit(context["observation"]["source_url"])
        for i in indices:
            owned[i] = _role_owned_entry(evidence[i])
            parts = urlsplit(evidence[i].get("source_url", "")); host = (parts.hostname or "").casefold()
            if (parts.scheme not in {"http", "https"} or parts.username is not None or parts.password is not None
                    or not (host == "polyu.edu.hk" or host.endswith(".polyu.edu.hk")) or parts.fragment
                    or (parts.scheme, parts.netloc, parts.path.rstrip("/")) != (reference.scheme, reference.netloc, reference.path.rstrip("/"))
                    or parse_qs(parts.query) not in ({}, {"sc_lang": ["en"]}, {"sc_lang": ["tc"]})):
                raise TeacherSyncError("Role owned entry is not the exact adopted official context.")
    if len({digest(c["selector"]) for c in contexts}) != len(contexts):
        raise TeacherSyncError("Duplicate adopted role context.")
    aliases = proof["english_aliases"]; allowed = {english}
    if not isinstance(aliases, list):
        raise TeacherSyncError("Role English aliases must be explicitly reviewed.")
    for alias in aliases:
        if (not isinstance(alias, dict) or set(alias) != {"name", "evidence_index"}
                or type(alias["evidence_index"]) is not int or alias["evidence_index"] not in owned or not proof["chinese_name"]):
            raise TeacherSyncError("An English alias needs the same complete Chinese name in its own adopted entry.")
        tokens, cjk = _role_name_parts(alias["name"], "")
        actual, paired_chinese = _role_name_parts(owned[alias["evidence_index"]]["name"], proof["chinese_name"])
        if not tokens or cjk or not paired_chinese or actual != tokens or tokens in allowed:
            raise TeacherSyncError("English alias is absent, redundant or contradicts its bilingual owned entry.")
        allowed.add(tokens)
    for indices in context_indices:
        parts = [_role_name_parts(owned[i]["name"], proof["chinese_name"]) for i in indices]
        if (any(latin and latin not in allowed for latin, _ in parts) or not any(latin for latin, _ in parts)
                or proof["chinese_name"] and not any(cjk for _, cjk in parts)):
            raise TeacherSyncError("Every adopted context must identify the same full reviewed person.")
        if len(indices) == 2:
            a, b = [evidence[i] for i in sorted(indices)]
            if (a["owner_locator"] != b["owner_locator"]
                    or {tuple(parse_qs(urlsplit(e["source_url"]).query).get("sc_lang", [])) for e in (a, b)} != {("en",), ("tc",)}):
                raise TeacherSyncError("Paired role language views must describe the same owned person slot.")
    direct = set()
    generic = {"the", "of", "and", "department", "school", "faculty", "university", "college", "institute", "centre", "center", "professor", "lecturer", "member", "external", "adjunct", "honorary"}
    for witness in proof["role_witnesses"]:
        if (not isinstance(witness, dict) or set(witness) != {"institution", "position", "legacy_fields", "evidence_index", "evidence_fields"}
                or type(witness["evidence_index"]) is not int or witness["evidence_index"] not in owned
                or any(not isinstance(witness[k], str) or not witness[k].strip() or witness[k] != witness[k].strip() for k in ("institution", "position"))
                or witness["institution"] == witness["position"] or not (set(name_tokens(witness["institution"])) - generic)
                or not (set(re.findall(r"[a-z]+", witness["position"].casefold())) - {"the", "of", "and", "department", "school", "faculty", "university", "college", "institute", "centre", "center"})):
            raise TeacherSyncError("Role witness requires a concrete named institution and appointment, not a generic rank.")
        old_fields, new_fields = witness["legacy_fields"], witness["evidence_fields"]
        if (not isinstance(old_fields, list) or not old_fields or any(not isinstance(k, str) for k in old_fields) or set(old_fields) - {"title", "grade"} or len(set(old_fields)) != len(old_fields)
                or not isinstance(new_fields, list) or not new_fields or any(not isinstance(k, str) for k in new_fields) or set(new_fields) - {"title", "grade", "desc"} or len(set(new_fields)) != len(new_fields)):
            raise TeacherSyncError("Role witness must preserve explicit old and owned field locations.")
        old_text = " ".join(legacy[k] for k in old_fields)
        new_text = " ".join(v for k in new_fields for v in owned[witness["evidence_index"]][k])
        if any(witness[k] not in old_text or witness[k] not in new_text for k in ("institution", "position")):
            raise TeacherSyncError("Exact institution and position must both occur in the original and owned roles.")
        direct.update(n for n, indices in enumerate(context_indices) if witness["evidence_index"] in indices)
    anchor_departments = {contexts[n]["observation"]["department"] for n in direct}
    for n, context in enumerate(contexts):
        link = context["affiliation"]
        if link is None:
            if n not in direct:
                raise TeacherSyncError("Adopted context has neither an old-role witness nor a reviewed bilingual affiliation bridge.")
            continue
        if (not proof["chinese_name"] or not isinstance(link, dict) or set(link) != {"evidence_index", "field", "value"}
                or type(link["evidence_index"]) is not int or link["evidence_index"] not in context_indices[n]
                or not isinstance(link["field"], str) or link["field"] not in {"title", "grade", "desc"} or not isinstance(link["value"], str)
                or link["value"] not in anchor_departments
                or not any(link["value"] in value for value in owned[link["evidence_index"]][link["field"]])
                or not _role_name_parts(owned[link["evidence_index"]]["name"], proof["chinese_name"])[1]):
            raise TeacherSyncError("Secondary role context needs its own full Chinese name and exact anchor-unit affiliation.")
    validate_corroborating_identifiers(decision["target_legacy_seed"]["corroborating_identifiers"])
    return allowed, sorted(owned)


def _role_state(decision, projection, teacher_id, selected, records, teachers, source_records, owners, bindings):
    locator = decision["target_legacy_seed"]; proof = locator["proof"]
    names, evidence_indices = _role_descriptor(decision, records[(locator["file"], locator["row"])], projection)
    contexts = proof["source_contexts"]
    if sorted((c["selector"] for c in contexts), key=digest) != sorted((_source_selector(r) for r in selected), key=digest):
        raise TeacherSyncError("Role proof adopted contexts differ from the exact source selectors.")
    for record in selected:
        context = next(c for c in contexts if c["selector"] == _source_selector(record))
        latin, _ = _role_name_parts(record.name, proof["chinese_name"])
        owned_names = {_role_name_parts(decision["evidence"][i]["owned_fields"]["name"], proof["chinese_name"])[0]
                       for i in context["owned_evidence_indices"]}
        if latin not in names or latin not in owned_names or {k: record.observation.get(k) for k in context["observation"]} != context["observation"]:
            raise TeacherSyncError("Role source name, reviewed alias or observation context differs.")
    def collision(name):
        return isinstance(name, str) and (any(set(tokens) <= set(name_tokens(name)) for tokens in names)
                                         or bool(proof["chinese_name"] and proof["chinese_name"] in name))
    if {uid for uid, teacher in teachers.items() if collision(teacher.name)} != {teacher_id}:
        raise TeacherSyncError("Role name veto found another current Teacher candidate.")
    if {key for key, row in records.items() if collision(row.get("name"))} != {(locator["file"], locator["row"])}:
        raise TeacherSyncError("Role name veto found another attached historical candidate.")
    candidates = [r for r in source_records if collision(r.name)]
    actual = sorted((_source_selector(r) for r in candidates), key=digest)
    if (any(not isinstance(s, dict) or set(s) != set(_source_selector(selected[0])) for s in proof["explained_source_selectors"])
            or sorted(proof["explained_source_selectors"], key=digest) != actual):
        raise TeacherSyncError("Role published candidates contain unexplained or stale source selectors.")
    if any(any(k in record.conflicts for k in ("orcid_id", "scopus_id", "researcherid_id", "profile_url")) for record in candidates):
        raise TeacherSyncError("Role explained source has conflicting person identifiers.")
    owner_state = reviewed_identifier_owners(teacher_id, proof["english_name"], candidates, source_records, owners, bindings,
        locator["corroborating_identifiers"], reviewed_selectors={digest(s) for s in actual})
    states = [{"selector": _source_selector(r), "relation_key": r.relation_key, "context_digest": r.context_digest,
               "observation_digest": digest(r.observation), "identifiers": r.identifiers, "permitted_binding_owner": teacher_id}
              for r in candidates]
    return {"projection": projection, "proof_kind": ROLE_PROOF, "proof_sha256": digest(proof),
            "owned_evidence_sha256": digest([decision["evidence"][i] for i in evidence_indices]),
            "explained_source_contexts": sorted(states, key=digest), "identifier_owners": owner_state}


def _safe_resource(value):
    try:
        return _resource(value)
    except TeacherSyncError:
        return None


def validate_legacy_holds(identities, fields, *, locator_key="target_legacy_seed"):
    """Every selected legacy target is binding-only, across the entire batch."""
    targets = {}
    for decision in identities.values():
        if locator_key in decision:
            teacher_id = str(decision.get("teacher_id", ""))
            prior = targets.setdefault(teacher_id, decision[locator_key])
            if prior != decision[locator_key]:
                raise TeacherSyncError("Multiple historical seed locators select the same teacher.")
    for teacher_id, locator in targets.items():
        decisions = fields.get(teacher_id, {})
        if set(decisions) != set(PROFILE_FIELDS):
            raise TeacherSyncError("Historical seed target requires all 22 explicit current profile holds.")
        for decision in [*decisions.values(), *(d for d in identities.values() if str(d.get("teacher_id")) == teacher_id)]:
            if decision.get(locator_key) != locator:
                raise TeacherSyncError("Historical target cannot mix ordinary identity or field overrides.")
        if any(d.get("retain") is not True or "before_value" not in d or "clear" in d for d in decisions.values()):
            raise TeacherSyncError("Historical seed mode cannot change or clear Teacher profile fields.")
    if any(locator_key in decision and teacher_id not in targets
           for teacher_id, decisions in fields.items() for decision in decisions.values()):
        raise TeacherSyncError("Historical profile holds require their explicit identity decision.")
    return targets
