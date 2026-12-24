"""Reviewed person continuity from frozen course files; never the current graph.

A reviewed subset is not a cryptographic proof of membership in its parent.
The release reviewer must verify that derivation once against the full parent.
"""
from __future__ import annotations

import hashlib
from html import unescape
import importlib
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

from teachers.services.teacher_department_evidence import DepartmentEvidenceError, safe_package_file, PDF_SUMMARY_EXCERPT_KIND, SUMMARY_EXCERPT_KIND, official_document_url
from teachers.services.teacher_legacy_seed import (
    _role_name_parts, _role_owned_entry, _reviewed_owned_fields, _source_selector,
    reviewed_identifier_owners, validate_corroborating_identifiers,
)
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, digest, name_tokens, personal_profile_identifier, email_identifier

FEATURE = "review_legacy_course_person_v1"
IDENTITY_FEATURE = "review_legacy_course_identity_continuity_v1"
IDENTITY_PROOF = "reviewed_official_identity_continuity_v1"
NORMALIZER = "course_0002_person_catalog25_v1"
PARSER_SHA256 = "c7b14d930fc436a89aa6cc35a535a93d00b91c9fde014b3821b1b894d4ea2c95"
CATALOG_FIELDS = ("name", "email", "department", *PROFILE_FIELDS)
SHA = re.compile(r"[0-9a-f]{64}\Z")


def course_attachment_inputs(files):
    return {name: checksum for entry in files for name, checksum in (
        (entry["path"], entry["sha256"]), (entry["derivation_file"], entry["derivation_sha256"]))}


def load_historical_course_files(entries, root, *, reserved_paths=()):
    if not isinstance(entries, list):
        raise TeacherSyncError("historical_course_files must be an array.")
    paths, files, records = [p.casefold() for p in reserved_paths], [], {}
    parser = _parser() if entries else None
    keys = {"path", "sha256", "records", "commit", "parent_sha256", "parent_records", "derivation_file", "derivation_sha256"}
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) != keys
                or any(not isinstance(entry[k], str) for k in keys - {"records", "parent_records"})
                or any(not SHA.fullmatch(entry[k]) for k in ("sha256", "parent_sha256", "derivation_sha256"))
                or re.fullmatch(r"[0-9a-f]{40}", entry["commit"]) is None
                or any(type(entry[k]) is not int or entry[k] <= 0 for k in ("records", "parent_records"))):
            raise TeacherSyncError("Historical course inventory requires exact provenance, hashes and positive counts.")
        documents = []
        for name, expected in course_attachment_inputs([entry]).items():
            folded = name.casefold()
            if any(folded == p or folded.startswith(p + "/") or p.startswith(folded + "/") for p in paths):
                raise TeacherSyncError("Historical course attachment path collision.")
            paths.append(folded)
            try:
                content = safe_package_file(root, name).read_bytes()
                if hashlib.sha256(content).hexdigest() != expected:
                    raise TeacherSyncError("Historical course attachment hash differs.")
                documents.append(json.loads(content))
            except (DepartmentEvidenceError, OSError, ValueError) as error:
                raise TeacherSyncError("Cannot read historical course attachment.") from error
        if len(documents) != 2:
            raise TeacherSyncError("Subset and derivation must be separate files.")
        subset, receipt = documents
        if (not isinstance(subset, dict) or set(subset) != {"version", "records"}
                or type(subset["version"]) is not int or subset["version"] != 1
                or not isinstance(subset["records"], list) or len(subset["records"]) != entry["records"]):
            raise TeacherSyncError("Historical course subset requires its exact version and records.")
        selected, seen = [], set()
        for row in subset["records"]:
            if (not isinstance(row, dict) or set(row) != {"original_row", "raw_digest", "record"}
                    or type(row["original_row"]) is not int or not 0 <= row["original_row"] < entry["parent_records"]
                    or row["original_row"] in seen or not isinstance(row["record"], dict)
                    or row["raw_digest"] != digest(row["record"])):
                raise TeacherSyncError("Historical subset row, type, digest or uniqueness differs.")
            seen.add(row["original_row"])
            selected.append({"original_row": row["original_row"], "raw_digest": row["raw_digest"]})
            records[entry["path"], row["original_row"]] = {"raw": row["record"], "receipt": receipt,
                "groups": _parsed_raw(row["record"], parser)}
        expected_parent = {"commit": entry["commit"], "sha256": entry["parent_sha256"], "records": entry["parent_records"]}
        expected_subset = {k: entry[k] for k in ("path", "sha256", "records")}
        if (not isinstance(receipt, dict) or set(receipt) != {"version", "parent", "subset", "selectors", "reviewer_kind", "review_reason", "review_report_sha256"}
                or type(receipt["version"]) is not int or receipt["version"] != 1
                or receipt["parent"] != expected_parent or receipt["subset"] != expected_subset
                or receipt["selectors"] != selected or receipt["reviewer_kind"] not in {"agent_investigated", "user_confirmed"}
                or not isinstance(receipt["review_reason"], str) or not receipt["review_reason"].strip()
                or not isinstance(receipt["review_report_sha256"], str) or not SHA.fullmatch(receipt["review_report_sha256"])):
            raise TeacherSyncError("Historical subset derivation differs from the reviewed parent/subset chain.")
        files.append(dict(entry))
    return tuple(files), records


def _parser():
    path = Path(__file__).resolve().parents[2] / "courses" / "migrations" / "0002_import_courses_from_database.py"
    if hashlib.sha256(path.read_bytes()).hexdigest() != PARSER_SHA256:
        raise TeacherSyncError("Frozen historical pure parser changed; review a new explicit version.")
    return importlib.import_module("courses.migrations.0002_import_courses_from_database")


def _parsed_raw(raw, parser):
    details = raw.get("details")
    if (not isinstance(details, dict) or not isinstance(raw.get("subject_code"), str)
        or not re.fullmatch(r"[A-Z]+[0-9][A-Z0-9]*", raw["subject_code"])
        or not isinstance(raw.get("yearsem_value"), str) or not re.fullmatch(r"[1-9][0-9]{3}[123]", raw["yearsem_value"])
        or not isinstance(raw.get("subject_title"), str) or not raw["subject_title"].strip()
        or str(details.get("co_offering_department") or "").strip().upper() == "INDUSTRIAL CENTRE"):
        raise TeacherSyncError("Historical raw requires explicit code/term/title and a person teaching record.")
    # The academic base and resulting calendar year must both remain four digits.
    if raw["yearsem_value"] in {"99992", "99993"}:
        raise TeacherSyncError("Historical term exceeds the four-digit calendar range.")
    primary = details.get("teaching_staff")
    if primary is not None and not isinstance(primary, str):
        raise TeacherSyncError("Historical primary staff must be text, not a coerced object.")
    def staff_list(value):
        if value is not None and (not isinstance(value, list) or any(not isinstance(item, str) for item in value)):
            raise TeacherSyncError("Historical staff lists must contain strings only.")
    staff_list(details.get("teaching_staff_all"))
    for key in ("teaching_staff_classes", "teaching_staff_groups"):
        groups = details.get(key)
        if groups is None:
            continue
        if not isinstance(groups, list) or any(not isinstance(group, dict) for group in groups):
            raise TeacherSyncError("Historical class/group staff containers must be arrays of objects.")
        for group in groups:
            if group.get("main_type") is not None and not isinstance(group["main_type"], str):
                raise TeacherSyncError("Historical main teaching type must be text.")
            for field in ("staff", "main_staff"):
                staff_list(group.get(field))
    parser._parse_year_sem(raw)  # Valid five-digit term: no timezone fallback.
    return parser._extract_teacher_name_sets(raw)


def _human_name(value):
    if (not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > 100
            or len(name_tokens(value)) < 2 or any(char in value for char in "/&+[]{}")
            or re.search(r"\b(?:unknown|applicable|announced|cancelled|canceled|group|centre|center|department|school|staff)\b", value, re.I)
            or value.casefold() in {"n a", "n/a", "na", "tba", "none", "nil"}):
        raise TeacherSyncError("Historical course locator requires a specific human name, never a placeholder.")


def _projection(decision, locator):
    projection = {field: "" for field in CATALOG_FIELDS}
    projection.update(name=locator["name"], department=locator["department"], tags=[], languages=[], years_experience=None)
    if decision.get("expected_existing_context") != {k: projection[k] for k in ("name", "email", "department")}:
        raise TeacherSyncError("Historical course requires its complete exact existing context.")
    return projection


def _descriptor(decision, records):
    locator = decision.get("target_legacy_course")
    if (not isinstance(locator, dict) or set(locator) != {"normalizer", "name", "department", "selectors", "proof", "corroborating_identifiers"}
            or locator["normalizer"] != NORMALIZER or not isinstance(locator["department"], str) or not locator["department"]
            or any(k in decision for k in ("target_identifiers", "target_binding_refs", "target_legacy_seed", "identifier_owner_contexts", "target_binding_state"))):
        raise TeacherSyncError("Historical course locator is invalid or mixed with another target mode.")
    _human_name(locator["name"])
    validate_corroborating_identifiers(locator["corroborating_identifiers"])
    selectors = locator["selectors"]
    if not isinstance(selectors, list) or not selectors:
        raise TeacherSyncError("Historical course locator requires finite exact raw selectors.")
    scopes, selected_rows, receipt_hashes = set(), set(), set()
    for selector in selectors:
        if (not isinstance(selector, dict) or set(selector) != {"file", "row", "raw_digest", "subject_code", "yearsem_value", "teacher_sets_digest"}
                or not isinstance(selector["file"], str) or type(selector["row"]) is not int):
            raise TeacherSyncError("Historical course raw selector must be complete.")
        key = selector["file"], selector["row"]
        item = records.get(key)
        if item is None or key in selected_rows or selector["raw_digest"] != digest(item["raw"]):
            raise TeacherSyncError("Historical course raw selector is stale or duplicated.")
        selected_rows.add(key)
        raw, details = item["raw"], item["raw"].get("details")
        department = raw.get("subject_offering_department") or details.get("offering_department") or ""
        if not isinstance(department, str) or department[:200] != locator["department"]:
            raise TeacherSyncError("Historical raw department differs from its catalogue projection.")
        groups = item["groups"]
        if (selector["subject_code"] != raw["subject_code"] or selector["yearsem_value"] != raw["yearsem_value"]
                or selector["teacher_sets_digest"] != digest(groups)
                or not any(locator["name"] in names for names in groups)):
            raise TeacherSyncError("Historical pure extraction, person, code or term differs.")
        scopes.add((raw["subject_code"], raw["yearsem_value"]))
        receipt_hashes.add(item["receipt"]["review_report_sha256"])
    if isinstance(locator["proof"], dict) and locator["proof"].get("kind") == IDENTITY_PROOF:
        projection = _projection(decision, locator)
        _identity_descriptor(decision, projection, receipt_hashes)
        return locator, projection
    if len(scopes) < 2:
        raise TeacherSyncError("Historical course v1 requires at least two exact subject/term claims.")
    proof = locator["proof"]
    if (not isinstance(proof, dict) or set(proof) != {"kind", "identity_reason", "profile_evidence", "cv_evidence", "derivation_review", "claims"}
            or proof["kind"] != "reviewed_official_cv_teaching_continuity_v1"
            or not isinstance(proof["identity_reason"], str) or not proof["identity_reason"].strip()):
        raise TeacherSyncError("Historical person continuity needs a concrete reviewed own-profile/CV proof.")
    evidence = decision.get("evidence", [])
    retained = []
    for key in ("profile_evidence", "cv_evidence"):
        ref = proof[key]
        if not isinstance(ref, dict) or set(ref) != {"source_url", "body_file", "body_sha256"}:
            raise TeacherSyncError("Historical profile/CV evidence reference must be exact.")
        matches = [e for e in evidence if all(e.get(k) == v for k, v in ref.items()) and e.get("receipt_file")]
        if len(matches) != 1:
            raise TeacherSyncError("Historical profile/CV evidence must identify one retained reviewed body and receipt.")
        if key == "profile_evidence" and not personal_profile_identifier(ref["source_url"]):
            raise TeacherSyncError("Historical CV must be linked from an official personal profile, not a roster.")
        retained.append(matches[0])
    profile, cv = retained
    links = re.findall(r"href\s*=\s*[\"']([^\"']+)[\"']", profile["excerpt"], re.I)
    if (cv["source_url"] not in {urljoin(profile["source_url"], unescape(link)) for link in links}
            or any(not set(name_tokens(locator["name"])).issubset(name_tokens(item["excerpt"])) for item in retained)
            or type(cv.get("document_page")) is not int or cv["document_page"] < 1):
        raise TeacherSyncError("Reviewed own-person excerpt, actual CV link or cited PDF page is incomplete.")
    published_emails = {email_identifier(value) for value in re.findall(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", cv["excerpt"])} - {""}
    if published_emails - {locator["corroborating_identifiers"].get("email")}:
        raise TeacherSyncError("All reviewed CV emails must be declared for reverse-owner checks.")
    review = proof["derivation_review"]
    if (not isinstance(review, dict) or set(review) != {"body_file", "body_sha256"}
            or not isinstance(review["body_file"], str) or not isinstance(review["body_sha256"], str)
            or receipt_hashes != {review["body_sha256"]}):
        raise TeacherSyncError("Historical subset independent review differs.")
    claims, used = proof["claims"], set()
    if not isinstance(claims, list):
        raise TeacherSyncError("Historical CV claims must be a finite array.")
    for claim in claims:
        if (not isinstance(claim, dict) or set(claim) != {"subject_code", "yearsem_value", "role", "page", "quote"}
                or type(claim["page"]) is not int or claim["page"] != cv["document_page"]
                or any(not isinstance(claim[k], str) for k in ("subject_code", "yearsem_value", "role", "quote"))
                or claim["role"] not in {"Tutor", "Teaching Assistant", "Lecturer", "Instructor"}
                or not isinstance(claim["quote"], str)):
            raise TeacherSyncError("Historical CV claim requires exact subject, term, role, page and reviewed quotation.")
        pair = claim["subject_code"], claim["yearsem_value"]
        if pair not in scopes or pair in used:
            raise TeacherSyncError("Historical CV claim scope differs or repeats.")
        used.add(pair)
        year = int(pair[1][:4])
        if (claim["quote"] not in retained[1]["excerpt"] or f'{claim["role"]} of {pair[0]}' not in claim["quote"]
                or f'{year}/{year + 1} Sem {pair[1][-1]}' not in claim["quote"]):
            raise TeacherSyncError("Historical CV claim differs from its retained reviewed quotation.")
    if used != scopes:
        raise TeacherSyncError("Historical CV claims must cover the exact selected course scopes.")
    return locator, _projection(decision, locator)


def _identity_descriptor(decision, projection, receipt_hashes=None):
    """Finite reviewed identity evidence, independent of inherited teaching claims.

    Owned summaries/alias interpretations require human review against the saved
    body. Literal quotes and hashes make that review reproducible, not automatic.
    The course offering department is deliberately absent from this proof.
    """
    proof = decision["target_legacy_course"]["proof"]
    keys = {"kind", "historical_teaching", "identity_reason", "derivation_review", "chinese_name",
            "identity_anchor", "english_aliases", "source_contexts", "explained_source_selectors"}
    if (set(proof) != keys or proof["historical_teaching"] != "retained_unverified"
            or not isinstance(proof["identity_reason"], str) or not proof["identity_reason"].strip()
            or not isinstance(proof["chinese_name"], str)
            or proof["chinese_name"] and re.fullmatch(r"[\u3400-\u9fff]+", proof["chinese_name"]) is None):
        raise TeacherSyncError("Identity continuity requires an explicit reviewed proof and unverified historical teaching boundary.")
    review = proof["derivation_review"]
    if (not isinstance(review, dict) or set(review) != {"body_file", "body_sha256"}
            or not isinstance(review["body_file"], str) or not review["body_file"].strip()
            or not isinstance(review["body_sha256"], str) or not SHA.fullmatch(review["body_sha256"])
            or receipt_hashes is not None and receipt_hashes != {review["body_sha256"]}):
        raise TeacherSyncError("Historical subset independent review differs.")
    evidence, owned, pdf_owners = decision.get("evidence"), {}, []
    if not isinstance(evidence, list):
        raise TeacherSyncError("Identity continuity requires retained owned evidence.")

    def entry(index):
        if type(index) is not int or not 0 <= index < len(evidence):
            raise TeacherSyncError("Identity witness must select one retained owned entry.")
        if index not in owned:
            witness = evidence[index]
            if isinstance(witness, dict) and witness.get("excerpt_kind") == PDF_SUMMARY_EXCERPT_KIND:
                pages, person = witness.get("pdf_pages"), witness.get("personal_page_evidence_index")
                if (witness.get("owned_scope") != "single_person_document" or not isinstance(pages, list) or not pages
                        or any(type(n) is not int or n < 1 for n in pages) or pages != sorted(set(pages))
                        or type(person) is not int or not 0 <= person < len(evidence) or person == index
                        or not isinstance(evidence[person], dict) or evidence[person].get("excerpt_kind") != SUMMARY_EXCERPT_KIND):
                    raise TeacherSyncError("Identity PDF needs reviewed pages and its retained personal DOM witness.")
                owned[index] = _reviewed_owned_fields(witness)
                entry(person)  # Validate the linked personal page as well.
                try:
                    links = evidence[person].get("owned_links")
                    if not isinstance(links, list) or official_document_url(witness.get("source_url")) not in [official_document_url(url) for url in links]:
                        raise TeacherSyncError("Identity PDF is not an explicit reviewed link of the person's own page.")
                except DepartmentEvidenceError as error:
                    raise TeacherSyncError(str(error)) from error
                pdf_owners.append((index, person))
            else:
                owned[index] = _role_owned_entry(witness)
            if not isinstance(evidence[index].get("source_url"), str):
                raise TeacherSyncError("Identity evidence needs its official source URL.")
            try:
                parts = urlsplit(evidence[index]["source_url"]); host = (parts.hostname or "").casefold()
            except ValueError as error:
                raise TeacherSyncError("Identity evidence source URL is invalid.") from error
            if (parts.scheme not in {"http", "https"} or parts.username is not None or parts.password is not None
                    or not (host == "polyu.edu.hk" or host.endswith(".polyu.edu.hk")) or parts.fragment):
                raise TeacherSyncError("Identity evidence must be an owned entry on the official university site.")
        return owned[index]

    legacy, _ = _role_name_parts(projection["name"], proof["chinese_name"])
    anchor = proof["identity_anchor"]
    if (not isinstance(anchor, dict) or set(anchor) != {"evidence_index", "institution", "position", "role_fields"}
            or any(not isinstance(anchor[k], str) or not anchor[k].strip() or anchor[k] != anchor[k].strip() for k in ("institution", "position"))
            or not isinstance(anchor["role_fields"], list) or not anchor["role_fields"]
            or any(not isinstance(k, str) or k not in {"title", "grade", "desc"} for k in anchor["role_fields"])
            or len(set(anchor["role_fields"])) != len(anchor["role_fields"])):
        raise TeacherSyncError("Identity anchor needs an explicitly located institution and personal role.")
    fields = entry(anchor["evidence_index"])
    generic = {"the", "of", "and", "department", "school", "faculty", "university", "college", "institute", "centre", "center", "professor", "lecturer", "member", "external", "adjunct", "honorary"}
    role_text = " ".join(v for k in anchor["role_fields"] for v in fields[k])
    if (_role_name_parts(fields["name"], proof["chinese_name"])[0] != legacy
            or not (set(name_tokens(anchor["institution"])) - generic)
            or not (set(re.findall(r"[a-z]+", anchor["position"].casefold())) - (generic - {"professor", "lecturer", "member", "external", "adjunct", "honorary"}))
            or anchor["institution"] == anchor["position"]
            or any(anchor[k] not in role_text for k in ("institution", "position"))):
        raise TeacherSyncError("Identity anchor must explicitly identify the old full name and a concrete institution/role; offering units are not evidence.")
    allowed = {legacy}
    if not isinstance(proof["english_aliases"], list):
        raise TeacherSyncError("Identity aliases must be explicitly reviewed, never inferred globally.")
    for alias in proof["english_aliases"]:
        if (not isinstance(alias, dict) or set(alias) != {"name", "evidence_index", "field", "quote", "reason"}
                or not isinstance(alias["field"], str) or alias["field"] not in {"name", "title", "grade", "desc"}
                or any(not isinstance(alias[k], str) or not alias[k].strip() for k in ("quote", "reason"))):
            raise TeacherSyncError("Identity alias needs an exact owned naming quotation and an explicit review reason.")
        _human_name(alias["name"])
        tokens, _ = _role_name_parts(alias["name"], proof["chinese_name"])
        fields = entry(alias["evidence_index"])
        text = fields[alias["field"]] if alias["field"] == "name" else " ".join(fields[alias["field"]])
        quote_tokens = set(name_tokens(alias["quote"]))
        if (tokens in allowed or alias["quote"] not in text or not set(tokens) <= quote_tokens
                or not set(legacy) <= quote_tokens
                or _role_name_parts(fields["name"], proof["chinese_name"])[0] not in {legacy, tokens}):
            raise TeacherSyncError("Identity alias quotation does not name both the old person and the reviewed local alias.")
        allowed.add(tokens)
    for document, person in pdf_owners:
        if any(_role_name_parts(owned[i]["name"], proof["chinese_name"])[0] not in allowed for i in (document, person)):
            raise TeacherSyncError("Identity PDF and its personal-page witness do not name the reviewed person.")
    contexts = proof["source_contexts"]
    if (not isinstance(contexts, list) or not contexts or not isinstance(proof["explained_source_selectors"], list)
            or not proof["explained_source_selectors"]):
        raise TeacherSyncError("Identity proof needs each adopted context and all published name candidates.")
    for context in contexts:
        if (not isinstance(context, dict) or set(context) != {"selector", "observation", "owned_evidence_indices"}
                or not isinstance(context["selector"], dict) or set(context["selector"]) != {"file", "row", "source_key", "raw_digest", "name", "department"}
                or type(context["selector"].get("row")) is not int or context["selector"]["row"] < 0
                or any(not isinstance(v, str) or not v for k, v in context["selector"].items() if k != "row")
                or not isinstance(context["observation"], dict) or set(context["observation"]) != {"department", "role_category", "source_url"}
                or any(not isinstance(v, str) or not v.strip() for v in context["observation"].values())):
            raise TeacherSyncError("Identity context needs the exact source selector and unchanged observation.")
        indices = context["owned_evidence_indices"]
        if not isinstance(indices, list) or not 1 <= len(indices) <= 2 or any(type(i) is not int for i in indices) or len(set(indices)) != len(indices):
            raise TeacherSyncError("Every adopted identity context requires its own one or two owned entries.")
        try:
            reference = urlsplit(context["observation"]["source_url"])
        except ValueError as error:
            raise TeacherSyncError("Identity observation source URL is invalid.") from error
        names = []
        for index in indices:
            fields = entry(index); parts = urlsplit(evidence[index]["source_url"])
            if evidence[index].get("excerpt_kind") != SUMMARY_EXCERPT_KIND:
                raise TeacherSyncError("Adopted directory contexts require their actual owned DOM entries.")
            if ((parts.scheme, parts.netloc, parts.path.rstrip("/")) != (reference.scheme, reference.netloc, reference.path.rstrip("/"))
                    or parse_qs(parts.query) not in (parse_qs(reference.query), {"sc_lang": ["en"]}, {"sc_lang": ["tc"]})):
                raise TeacherSyncError("Identity owned entry is not the exact adopted source context.")
            names.append(_role_name_parts(fields["name"], proof["chinese_name"]))
        if any(latin and latin not in allowed for latin, _ in names) or not any(latin for latin, _ in names):
            raise TeacherSyncError("Identity context must name the full reviewed person or its explicitly witnessed alias.")
        if len(indices) == 2:
            a, b = [evidence[i] for i in indices]
            if (a["owner_locator"] != b["owner_locator"]
                    or {tuple(parse_qs(urlsplit(e["source_url"]).query).get("sc_lang", [])) for e in (a, b)} != {("en",), ("tc",)}):
                raise TeacherSyncError("Identity language views must identify the same owned person slot.")
    if len({digest(c["selector"]) for c in contexts}) != len(contexts):
        raise TeacherSyncError("Duplicate adopted identity context.")
    if proof["chinese_name"] and not any(_role_name_parts(fields["name"], proof["chinese_name"])[1] for fields in owned.values()):
        raise TeacherSyncError("Identity Chinese name lacks an explicit owned-name witness.")
    return allowed, sorted(owned)


def _identity_state(decision, projection, teacher_id, selected, teachers, source_records, owners, bindings):
    locator = decision["target_legacy_course"]; proof = locator["proof"]
    names, evidence_indices = _identity_descriptor(decision, projection)
    if sorted((c["selector"] for c in proof["source_contexts"]), key=digest) != sorted((_source_selector(r) for r in selected), key=digest):
        raise TeacherSyncError("Identity proof adopted contexts differ from the exact source selectors.")
    for record in selected:
        context = next(c for c in proof["source_contexts"] if c["selector"] == _source_selector(record))
        owned_names = {_role_name_parts(decision["evidence"][i]["owned_fields"]["name"], proof["chinese_name"])[0] for i in context["owned_evidence_indices"]}
        if (_role_name_parts(record.name, proof["chinese_name"])[0] not in owned_names
                or {k: record.observation.get(k) for k in context["observation"]} != context["observation"]):
            raise TeacherSyncError("Identity source name or observation differs from its own reviewed entry.")
    def collision(name):
        return isinstance(name, str) and (any(set(tokens) <= set(name_tokens(name)) for tokens in names)
                                         or bool(proof["chinese_name"] and proof["chinese_name"] in name))
    if {uid for uid, teacher in teachers.items() if collision(teacher.name)} != {teacher_id}:
        raise TeacherSyncError("Identity name veto found another existing Teacher candidate.")
    candidates = [r for r in source_records if collision(r.name)]
    actual = sorted((_source_selector(r) for r in candidates), key=digest)
    if (any(not isinstance(s, dict) or set(s) != set(_source_selector(selected[0])) or type(s.get("row")) is not int for s in proof["explained_source_selectors"])
            or sorted(proof["explained_source_selectors"], key=digest) != actual):
        raise TeacherSyncError("Identity published candidates contain unexplained or stale source selectors.")
    if any(any(k in r.conflicts for k in ("orcid_id", "scopus_id", "researcherid_id", "profile_url")) for r in candidates):
        raise TeacherSyncError("Identity explained source has conflicting person identifiers.")
    evidence_identifiers = set()
    for index in evidence_indices:
        entry = decision["evidence"][index]
        if profile := personal_profile_identifier(entry["source_url"]):
            evidence_identifiers.add(("profile_url", profile))
        evidence_identifiers.update(("email", email_identifier(value)) for value in re.findall(
            r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", entry["excerpt"]))
    owner_state = reviewed_identifier_owners(teacher_id, projection["name"], candidates, source_records, owners, bindings,
        locator["corroborating_identifiers"], reviewed_selectors={digest(s) for s in actual}, evidence_identifiers=evidence_identifiers)
    states = [{"selector": _source_selector(r), "relation_key": r.relation_key, "context_digest": r.context_digest,
               "observation_digest": digest(r.observation), "identifiers": r.identifiers, "permitted_binding_owner": teacher_id} for r in candidates]
    return {"projection": projection, "proof_kind": IDENTITY_PROOF, "proof_digest": digest(locator),
            "historical_teaching": "retained_unverified", "owned_evidence_sha256": digest([decision["evidence"][i] for i in evidence_indices]),
            "explained_source_contexts": sorted(states, key=digest), "identifier_owners": owner_state}


def resolve_legacy_course(decision, *, records, teachers, source_records, owners, bindings, cache=None):
    cache_key = digest({k: decision[k] for k in ("target_legacy_course", "expected_existing_context", "source_selectors",
        "legacy_course_source_selectors", "legacy_course_state", "evidence", "target_identifiers", "target_binding_refs",
        "target_legacy_seed", "identifier_owner_contexts", "target_binding_state") if k in decision})
    if cache is not None and cache_key in cache:
        return cache[cache_key]
    locator, projection = _descriptor(decision, records)
    candidates = [pk for pk, teacher in teachers.items() if all(type(getattr(teacher, k)) is type(v) and getattr(teacher, k) == v for k, v in projection.items())]
    if len(candidates) != 1:
        raise TeacherSyncError("Historical course catalogue projection is absent, changed or not unique.")
    teacher_id, selected = candidates[0], []
    identity = locator["proof"]["kind"] == IDENTITY_PROOF
    indexed = {(r.file, r.row): r for r in source_records}
    selectors = decision.get("legacy_course_source_selectors", decision.get("source_selectors"))
    if not isinstance(selectors, list) or not selectors:
        raise TeacherSyncError("Historical course needs exact current source selectors.")
    for selector in selectors:
        record = indexed.get((selector.get("file"), selector.get("row"))) if isinstance(selector, dict) else None
        expected = {k: getattr(record, k) for k in ("file", "row", "source_key", "raw_digest", "name", "department")} if record else None
        if (record is None or selector != expected or not identity and (name_tokens(record.name) != name_tokens(projection["name"])
                or record.fields.get("profile_url") != locator["proof"]["profile_evidence"]["source_url"])
                or any(k in record.conflicts for k in ("profile_url", "orcid_id", "scopus_id", "researcherid_id"))):
            raise TeacherSyncError("Historical current source person, profile or identifier conflicts differ.")
        selected.append(record)
    if len({(r.file, r.row) for r in selected}) != len(selected):
        raise TeacherSyncError("Duplicate historical current source selector.")
    state = (_identity_state(decision, projection, teacher_id, selected, teachers, source_records, owners, bindings) if identity else
        {"projection": projection, "proof_digest": digest(locator), "identifier_owners": reviewed_identifier_owners(
            teacher_id, projection["name"], selected, source_records, owners, bindings, locator["corroborating_identifiers"])})
    if "legacy_course_state" in decision and decision["legacy_course_state"] != state:
        raise TeacherSyncError("Historical course owner state changed since compilation.")
    if cache is not None:
        cache[cache_key] = (teacher_id, state)
    return teacher_id, state
