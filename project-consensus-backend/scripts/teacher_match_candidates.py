#!/usr/bin/env python3
"""Nominate existing Teacher identities offline; never approve or apply them.

Inputs are a Teacher JSON export and normalized sync-plan/deferred JSON. An
optional --aliases export supplies *previously reviewed* identities, not names
borrowed from the unapproved source. Every result remains a research candidate,
including a unique email or a single name candidate. No Django, database, HTTP,
Git, source rewriting, or import of the application's normalizer is involved.

Example (run from the backend):
    python scripts/teacher_match_candidates.py --teachers Teachers.json \
        --sources deferred.json --aliases adopted-core-fields.json \
        --output candidates.json

--sources can be repeated. Supplying only deferred rows cannot establish the
absence of identifier collisions in the omitted source; reported collision
guards are retained. To audit all source owners supply normalized adopted rows
too. Output is deliberately not a portable review or an apply plan.

With --bindings, invert the nominations into exactly one research classification
per unbound Teacher UUID. --course-created-teachers optionally supplies the
frozen origin inventory; empty email is never used to infer that origin.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from functools import lru_cache
import hashlib
from itertools import permutations
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit


IDENTIFIERS = ("email", "profile_url", "orcid", "scopus", "researcherid")
TITLES = frozenset({"prof", "professor", "dr", "mr", "mrs", "ms", "miss",
                    "associate", "assistant", "asst", "assoc", "ir"})
CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]+")
ROLE_PARENS = re.compile(r"(?i)^\s*(?:part[ -]?time|half[ -]?time|full[ -]?time|"
                         r"retired|visiting|honorary|adjunct|deceased|on leave|emeritus|acting)\s*$")
NONPERSON = re.compile(r"(?i)\b(?:unknown|vacant|vacancy|tbc|tba|staff|department|"
                       r"centre|center|university)\b|\bn\s*[/.-]\s*a\b|[&/]")
HEX64 = re.compile(r"[0-9a-f]{64}")
RULE_ORDER = {"strong_identifier": 0, "strict_tokens": 1, "latin_tokens": 2,
              "compact_tokens": 3, "explicit_initials": 4, "prior_candidate": 5}


class CandidateInputError(ValueError):
    """Malformed or contradictory offline input; never silently repaired."""


def shape_flags(name):
    """Research-only label triage; never strip names or alter nominations."""
    flags = []
    if NONPERSON.search(name):
        flags.append("existing_placeholder_or_combined_label_marker")
    if re.search(r"(?i)(?<!\w)not[\s_-]+applicable(?!\w)", name):
        flags.append("explicit_not_applicable_placeholder")
    if "_" in name:
        flags.append("underscore_label")
        if re.search(r"(?<![A-Za-z0-9])[A-Z]{2,5}[0-9][A-Z0-9]{2,7}(?![A-Za-z0-9])", name):
            flags.append("embedded_course_code_with_underscore")
    return flags


def canonical_url(value):
    parts = urlsplit(value.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(),
                       parts.path.rstrip("/"), parts.query, ""))


def official_personal_profile(value):
    """Conservative nomination shape, never proof of the person's ownership."""
    parts = urlsplit(value)
    host = (parts.hostname or "").lower()
    if not (host == "polyu.edu.hk" or host.endswith(".polyu.edu.hk")):
        return False
    path = [x.casefold() for x in parts.path.split("/") if x]
    rosters = {"academic-staff", "academic-and-teaching-staff", "academic-and-research-staff",
               "supporting-staff", "administrative-staff", "technical-staff", "research-staff",
               "research-students", "academic-advisors", "honorary-staff", "people", "persons", "person"}
    return any(((segment == "people" and len(path) - i - 1 >= 2)
                or (segment in {"person", "persons"} and len(path) - i - 1 == 1))
               and path[-1] not in rosters for i, segment in enumerate(path))


def strict_tokens(name):
    """Mirror the old token comparison only for nomination, not source keys."""
    return tuple(sorted(w for w in re.findall(r"[^\W_]+", name.casefold()) if w not in TITLES))


def latin_words(name):
    normalized = unicodedata.normalize("NFKD", CJK.sub(" ", name))
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    words = [w.casefold() for w in re.findall(r"[A-Za-z]+", normalized)]
    # Only known prefix titles. Hon, Senior, LI and NG may be actual names.
    while words and words[0] in TITLES:
        words.pop(0)
    return tuple(words)


@lru_cache(maxsize=None)
def name_forms(name):
    forms = [(latin_words(name), "whole_name")]
    without_role = re.sub(r"\(([^()]*)\)",
        lambda m: " " if ROLE_PARENS.fullmatch(m.group(1)) else m.group(0), name)
    if without_role != name:
        forms.append((latin_words(without_role), "explicit_role_parenthesis_removed"))
    return tuple(dict.fromkeys((words, reason) for words, reason in forms if words))


def compact_keys(words):
    if not 1 <= len(words) <= 5 or sum(map(len, words)) < 6:
        return ()
    return tuple(sorted({"".join(p) for p in permutations(words)}))


def initial_keys(words):
    """Full word anchor >=3 chars; actual one-letter initials on one side.

    Full names sharing initials never match this rule. Uppercase two/three
    letter tokens are not expanded, since LI/NG/HON may be surnames or names.
    """
    if len(words) < 2:
        return ()
    return tuple(sorted({(word, len(words) - 1,
                          "".join(sorted(w[0] for j, w in enumerate(words) if j != i)))
                         for i, word in enumerate(words) if len(word) >= 3}))


@lru_cache(maxsize=None)
def initial_form_words(name, variant):
    """Keep embedded apostrophes inside full words for the initial guard only."""
    if variant == "explicit_role_parenthesis_removed":
        name = re.sub(r"\(([^()]*)\)",
            lambda m: " " if ROLE_PARENS.fullmatch(m.group(1)) else m.group(0), name)
    elif variant != "whole_name":
        return ()
    normalized = unicodedata.normalize("NFKD", CJK.sub(" ", name))
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    normalized = normalized.replace("’", "'").replace("‘", "'")
    words = [w.casefold() for w in re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)*", normalized)]
    while words and words[0] in TITLES:
        words.pop(0)
    return tuple(words)


def initial_forms_compatible(source_words, target_words):
    """Every unmatched full word needs a real initial on the other side.

    Cancel equal full words first, retaining a complete anchor of at least three
    letters. Different full words cannot match each other by their initials.
    Counters preserve repeated words and allow initials on either side without
    assuming name order.
    """
    if len(source_words) != len(target_words) or not any(
            len(word) == 1 for word in source_words + target_words):
        return False
    source_full = Counter(word for word in source_words if len(word) > 1)
    target_full = Counter(word for word in target_words if len(word) > 1)
    common = source_full & target_full
    if not any(sum(letter.isalpha() for letter in word) >= 3 for word in common):
        return False
    source_initials = Counter(word for word in source_words if len(word) == 1)
    target_initials = Counter(word for word in target_words if len(word) == 1)
    source_needs = Counter(word[0] for word in (source_full - common).elements())
    target_needs = Counter(word[0] for word in (target_full - common).elements())
    if source_needs - target_initials or target_needs - source_initials:
        return False
    return source_initials - target_needs == target_initials - source_needs


def _text(row, field, default=""):
    value = row.get(field, default)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise CandidateInputError(f"{field} must be a string or null")
    return value


def _identifiers(row, *, target=False):
    supplied = row.get("identifiers")
    if supplied is None:
        supplied = {"email": row.get("email", ""), "profile_url": row.get("profile_url", ""),
                    **{kind: row.get(kind + "_id", "") for kind in IDENTIFIERS[2:]}}
    if not isinstance(supplied, dict) or set(supplied) - set(IDENTIFIERS):
        raise CandidateInputError("identifiers must contain supported identifier kinds")
    values, invalid = {}, []
    for kind in IDENTIFIERS:
        value = _text(supplied, kind).strip()
        if kind == "email":
            # Conservative offline candidate syntax, not a replacement for
            # the Django source validator. Literal invalid values stay flagged.
            if value and not re.fullmatch(r"[^\s@<>]+@[^\s@<>.]+(?:\.[^\s@<>.]+)+", value):
                invalid.append({"kind": kind, "published_value": value})
                value = ""
            value = value.casefold()
        elif kind == "profile_url" and value:
            parts = urlsplit(value)
            if parts.scheme.lower() not in {"http", "https"} or not parts.netloc or parts.username or parts.password:
                invalid.append({"kind": kind, "published_value": value})
                value = ""
            else:
                value = canonical_url(value)
                if not target and not official_personal_profile(value):
                    invalid.append({"kind": kind, "published_value": value,
                                    "reason": "reference_not_automatic_person_identity"})
                    value = ""
        values[kind] = value
    return values, invalid


def _rows(document, kind):
    if isinstance(document, list):
        return document
    if not isinstance(document, dict):
        raise CandidateInputError(f"{kind} input must be a list or a JSON object")
    if kind == "sources" and isinstance(document.get("payload"), dict):
        result = document["payload"].get("deferred")
    else:
        result = document.get("records", document.get(kind))
    if not isinstance(result, list):
        raise CandidateInputError(f"{kind} input does not contain a record list")
    return result


def _selector(row):
    if (not isinstance(row.get("file"), str) or not row["file"]
            or type(row.get("row")) is not int or row["row"] < 0
            or any(not isinstance(row.get(key), str) or not HEX64.fullmatch(row[key])
                   for key in ("source_key", "raw_digest"))):
        raise CandidateInputError("source requires exact file/row/source_key/raw_digest guards")
    return {key: row[key] for key in ("file", "row", "source_key", "raw_digest")}


def _source(row):
    if not isinstance(row, dict):
        raise CandidateInputError("source row must be an object")
    selector = _selector(row)
    nested = row.get("source", row)
    if not isinstance(nested, dict):
        raise CandidateInputError("source context must be an object")
    ids = row.get("identifiers")
    if ids is None and isinstance(row.get("identity_evidence"), dict):
        ids = row["identity_evidence"].get("identifiers")
    normalized_ids, invalid = _identifiers({**nested, **({"identifiers": ids} if ids is not None else {})})
    prior = row.get("candidates", [])
    if not isinstance(prior, list) or any(not isinstance(x, str) for x in prior):
        raise CandidateInputError("prior candidates must be string IDs")
    collisions = row.get("source_identifier_collisions", [])
    if not isinstance(collisions, list):
        raise CandidateInputError("source identifier collisions must be a list")
    prior_refs = row.get("prior_candidate_references", {})
    if (not isinstance(prior_refs, dict) or set(prior_refs) - set(prior)
            or any(not isinstance(refs, list) or not refs for refs in prior_refs.values())):
        raise CandidateInputError("prior candidate references must belong to supplied candidates")
    return {"selector": selector, "name": _text(nested, "name"),
            "department": _text(nested, "department"), "identifiers": normalized_ids,
            "invalid_identifiers": invalid, "prior_candidates": sorted(set(prior)),
            "prior_candidate_list_supplied": "candidates" in row,
            "prior_candidate_references": prior_refs,
            "reported_source_identifier_collisions": collisions,
            "prior_report_category": row.get("report_category"),
            "source_url": _text(nested, "source_url"),
            "source_profile_url": _text(nested, "profile_url")}


def nominate(teachers, sources, aliases=(), *, provenance=None):
    """Return deterministic research candidates. This cannot produce approvals."""
    targets, target_ids, target_invalid, owners = {}, {}, {}, defaultdict(set)
    for original in teachers:
        if not isinstance(original, dict):
            raise CandidateInputError("Teacher row must be an object")
        row = {**original.get("fields", {}), "id": original.get("pk")} if "fields" in original else original
        tid = row.get("id")
        if not isinstance(tid, str) or not tid or tid in targets:
            raise CandidateInputError("Teacher IDs must be nonempty unique strings")
        targets[tid] = {key: _text(row, key) for key in ("name", "email", "department")}
        target_ids[tid], target_invalid[tid] = _identifiers(row, target=True)
        for kind, value in target_ids[tid].items():
            if value:
                owners[kind, value].add(tid)
    normalized = {}
    for original in sources:
        row = _source(original)
        occurrence = (row["selector"]["file"], row["selector"]["row"])
        if occurrence in normalized and normalized[occurrence] != row:
            raise CandidateInputError("one physical source occurrence has contradictory input guards")
        normalized[occurrence] = row
    source_rows = [normalized[key] for key in sorted(normalized)]
    source_owners = defaultdict(list)
    for row in source_rows:
        for kind, value in row["identifiers"].items():
            if value:
                source_owners[kind, value].append(row)

    forms = [(tid, context["name"], {"kind": "legacy_display_name"}) for tid, context in sorted(targets.items())]
    alias_accepted, alias_skipped = 0, Counter()
    for index, alias in enumerate(aliases):
        if not isinstance(alias, dict):
            raise CandidateInputError("alias row must be an object")
        evidence = alias.get("identity_evidence", {})
        if not isinstance(evidence, dict) or evidence.get("method") != "reviewed":
            alias_skipped["not_explicitly_reviewed_identity"] += 1
            continue
        tid = alias.get("teacher_id")
        if tid not in targets:
            raise CandidateInputError("reviewed alias target is absent from Teacher snapshot")
        selector = _selector(alias)
        if evidence.get("source_key") != selector["source_key"] or evidence.get("raw_digest") != selector["raw_digest"]:
            raise CandidateInputError("reviewed alias evidence differs from exact source guards")
        context = alias.get("source")
        name = _text(context, "name") if isinstance(context, dict) else ""
        if not name.strip() or not isinstance(evidence.get("review_reason"), str) or not evidence["review_reason"].strip():
            raise CandidateInputError("reviewed alias requires original name and review reason")
        forms.append((tid, name, {"kind": "previously_reviewed_source_alias", "alias_input_row": index,
            "approval_input_ref": "input_provenance.reviewed_alias_inputs",
            "source_selector": selector, "review_reason": evidence["review_reason"],
            "source_url": _text(context, "source_url")}))
        alias_accepted += 1

    indexes = {kind: defaultdict(list) for kind in ("strict_tokens", "latin_tokens", "compact_tokens", "explicit_initials")}
    for tid, name, basis in forms:
        if NONPERSON.search(name) or not strict_tokens(name):
            continue
        indexes["strict_tokens"][strict_tokens(name)].append((tid, name, basis, "whole_name", False))
        for words, variant in name_forms(name):
            item = (tid, name, basis, variant, any(len(w) == 1 for w in words))
            if len(words) >= 2 and sum(map(len, words)) >= 5:
                indexes["latin_tokens"][tuple(sorted(words))].append(item)
            for key in compact_keys(words):
                indexes["compact_tokens"][key].append(item)
            for key in initial_keys(words):
                indexes["explicit_initials"][key].append(item)

    def candidate_hits(row):
        hits = defaultdict(list)

        def add(tid, match):
            if match not in hits[tid]:
                hits[tid].append(match)

        def collect(rule, key, variant, has_initial=False):
            for tid, name, basis, target_variant, target_initial in indexes[rule].get(key, ()):
                if rule == "explicit_initials":
                    if not (has_initial or target_initial):
                        continue
                    if not initial_forms_compatible(initial_form_words(row["name"], variant),
                                                    initial_form_words(name, target_variant)):
                        continue
                add(tid, {"rule": rule, "source_variant": variant,
                          "matched_name": name, "target_variant": target_variant,
                          "name_basis": basis})

        for kind, value in row["identifiers"].items():
            if value:
                for tid in sorted(owners.get((kind, value), ())):
                    add(tid, {"rule": "strong_identifier", "kind": kind, "value": value,
                              "ownership_not_certified_by_this_tool": True})
        if not NONPERSON.search(row["name"]):
            collect("strict_tokens", strict_tokens(row["name"]), "whole_name")
            for words, variant in name_forms(row["name"]):
                if len(words) >= 2 and sum(map(len, words)) >= 5:
                    collect("latin_tokens", tuple(sorted(words)), variant)
                for key in compact_keys(words):
                    collect("compact_tokens", key, variant)
                for key in initial_keys(words):
                    collect("explicit_initials", key, variant, any(len(w) == 1 for w in words))
        for tid in row["prior_candidates"]:
            if tid not in targets:
                raise CandidateInputError("prior candidate is absent from Teacher snapshot")
            add(tid, {"rule": "prior_candidate", "references": row["prior_candidate_references"].get(tid, [])})

        return hits

    results, rule_counts = [], Counter()
    for row in source_rows:
        hits = candidate_hits(row)
        collisions = []
        for kind, value in row["identifiers"].items():
            if not value:
                continue
            contexts = source_owners[kind, value]
            if len({strict_tokens(x["name"]) for x in contexts}) > 1:
                collisions.append({"kind": kind, "value": value,
                    "provided_source_selectors": [x["selector"] for x in contexts],
                    "published_names": sorted({x["name"] for x in contexts})})

        candidates = []
        for tid in sorted(hits):
            existing_ids = target_ids[tid]
            equal, different, other_owners = [], [], []
            for kind, value in row["identifiers"].items():
                if not value:
                    continue
                if value == existing_ids.get(kind):
                    equal.append(kind)
                elif existing_ids.get(kind):
                    different.append({"kind": kind, "source": value, "target": existing_ids[kind]})
                if other := sorted(owners.get((kind, value), set()) - {tid}):
                    other_owners.append({"kind": kind, "value": value, "other_teacher_ids": other})
            flags = []
            if any(x["kind"] != "profile_url" for x in different):
                flags.append("different_nonempty_person_identifiers_require_exact_review")
            if other_owners:
                flags.append("source_identifier_has_other_legacy_owners")
            if collisions or row["reported_source_identifier_collisions"]:
                flags.append("source_identifier_conflicting_published_names")
            source_cjk = "".join(CJK.findall(unicodedata.normalize("NFKC", row["name"])))
            target_cjk = "".join(CJK.findall(unicodedata.normalize("NFKC", targets[tid]["name"])))
            if source_cjk and target_cjk and source_cjk != target_cjk:
                flags.append("different_published_cjk_names_require_exact_review")
            if NONPERSON.search(row["name"]) or NONPERSON.search(targets[tid]["name"]):
                flags.append("placeholder_institution_or_combined_name")
            if "(" in row["name"] or "(" in targets[tid]["name"]:
                flags.append("parenthetical_qualifier_preserved_not_an_approved_alias")
            if row["invalid_identifiers"] or target_invalid[tid]:
                flags.append("invalid_literal_identifier_not_used_for_matching")
            matches = sorted(hits[tid], key=lambda x: (RULE_ORDER[x["rule"]], json.dumps(x, sort_keys=True, ensure_ascii=False)))
            for rule in {x["rule"] for x in matches}:
                rule_counts[rule] += 1
            candidates.append({"teacher_id": tid, "expected_existing_context": targets[tid],
                "target_identifiers": existing_ids,
                "all_target_identifier_owner_contexts": {kind: [
                    {"teacher_id": owner, **targets[owner]} for owner in sorted(owners[kind, value])]
                    for kind, value in existing_ids.items() if value},
                "matches": matches, "equal_identifiers": equal,
                "differing_nonempty_identifiers": different,
                "source_identifier_other_owners": other_owners, "review_flags": flags,
                "identity_approved": False, "apply_allowed": False})
        results.append({"source_selector": {**row["selector"], "name": row["name"], "department": row["department"]},
            "source_identifiers": row["identifiers"], "source_url": row["source_url"],
            "invalid_literal_identifiers": row["invalid_identifiers"],
            "source_identifier_collisions": collisions,
            "reported_source_identifier_collisions": row["reported_source_identifier_collisions"],
            "prior_report_category": row["prior_report_category"],
            "prior_candidate_list_supplied": row["prior_candidate_list_supplied"],
            "prior_candidate_ids": row["prior_candidates"], "candidate_count": len(candidates),
            "candidates": candidates, "identity_approved": False, "apply_allowed": False})

    zero_prior = [row for row in results if row["prior_candidate_list_supplied"] and not row["prior_candidate_ids"]]
    gained = [row for row in zero_prior if row["candidate_count"]]
    initial_only = [row for row in gained if all(
        match["rule"] == "explicit_initials" for candidate in row["candidates"] for match in candidate["matches"])]
    previous_category_zero = [row for row in results
                              if row["prior_report_category"] == "no_existing_teacher_candidate"]
    summary = {"teacher_snapshot_rows": len(targets), "provided_source_physical_rows": len(results),
        "source_contexts": len({r["source_selector"]["source_key"] for r in results}),
        "prior_zero_candidate_rows": len(zero_prior),
        "source_rows_without_prior_candidate_baseline": sum(not r["prior_candidate_list_supplied"] for r in results),
        "previous_no_existing_teacher_candidate_category_rows": len(previous_category_zero),
        "previous_no_candidate_category_to_one_rows": sum(r["candidate_count"] == 1 for r in previous_category_zero),
        "previous_no_candidate_category_to_multiple_rows": sum(r["candidate_count"] > 1 for r in previous_category_zero),
        "zero_to_one_candidate_rows": sum(r["candidate_count"] == 1 for r in gained),
        "zero_to_multiple_candidate_rows": sum(r["candidate_count"] > 1 for r in gained),
        "new_initial_only_rows": len(initial_only),
        "remaining_zero_candidate_rows": sum(not r["candidate_count"] for r in zero_prior),
        "all_zero_candidate_rows": sum(not r["candidate_count"] for r in results),
        "all_one_candidate_rows": sum(r["candidate_count"] == 1 for r in results),
        "all_multiple_candidate_rows": sum(r["candidate_count"] > 1 for r in results),
        "candidate_rows_with_review_flags": sum(any(c["review_flags"] for c in r["candidates"]) for r in results),
        "rule_candidate_pairs_nonadditive": dict(sorted(rule_counts.items())),
        "reviewed_alias_rows_used": alias_accepted, "alias_rows_skipped": dict(sorted(alias_skipped.items())),
        "identity_approvals": 0, "bindings_applied": 0, "database_writes": 0}
    return {"version": 1, "kind": "offline_teacher_identity_candidates_not_approval",
        "normalizer_changes": False, "apply_allowed": False, "input_provenance": provenance or {},
        "scope": "Only supplied normalized rows; reported global collision guards remain visible. A unique candidate is not identity evidence.",
        "summary": summary, "records": results}


def classify_unbound(teachers, sources, nominations, bindings, *, course_created_ids=(), provenance=None):
    """Invert research nominations without approving, deleting or merging anyone.

    Conflicts mean a concrete unresolved ownership/identity competition, not a
    determination that the people are different. A short-name/initial match to
    several people alone does not establish a conflict. Exact full-name rivals
    are distinguished and retained with their existing contexts.
    """
    target_rows = {}
    for original in teachers:
        row = {**original.get("fields", {}), "id": original.get("pk")} if "fields" in original else original
        tid = row.get("id")
        if not isinstance(tid, str) or not tid or tid in target_rows:
            raise CandidateInputError("Teacher IDs must be nonempty unique strings")
        target_rows[tid] = row
    origin_ids = set(course_created_ids)
    if len(origin_ids) != len(course_created_ids) or origin_ids - target_rows.keys():
        raise CandidateInputError("course-created origin IDs must be unique and present in Teacher snapshot")
    binding_ids, natural_keys, bound, binding_counts = set(), {}, set(), Counter()
    for binding in bindings:
        if not isinstance(binding, dict) or binding.get("teacher_id") not in target_rows:
            raise CandidateInputError("binding target is absent from Teacher snapshot")
        keys = ("id", "namespace", "binding_kind", "relation_key", "context_digest")
        if any(not isinstance(binding.get(k), str) or not binding[k] for k in keys):
            raise CandidateInputError("binding requires its complete natural key and ID")
        key = tuple(binding[k] for k in keys[1:])
        if binding["id"] in binding_ids or key in natural_keys:
            raise CandidateInputError("duplicate binding ID or natural key")
        binding_ids.add(binding["id"]); natural_keys[key] = binding
        bound.add(binding["teacher_id"]); binding_counts[binding["teacher_id"]] += 1
    source_rows = {}
    for source in sources:
        normalized = _source(source)
        key = normalized["selector"]["file"], normalized["selector"]["row"]
        for field in ("namespace", "relation_key", "context_digest"):
            if not isinstance(source.get(field), str) or not source[field]:
                raise CandidateInputError("target classification requires source namespace/relation/context")
        if key in source_rows and source_rows[key] != source:
            raise CandidateInputError("source occurrence has contradictory context")
        source_rows[key] = source
    exact_names = defaultdict(list)
    for tid, row in target_rows.items():
        words = strict_tokens(_text(row, "name"))
        # Exact labels may contain initials: two identical "E. Mira Sample"
        # UUIDs still compete. This does not expand initials or equate different
        # complete names; single labels and initial-only strings remain weak.
        if len(words) >= 2 and any(len(word) > 1 for word in words) and not NONPERSON.search(row["name"]):
            exact_names[words].append(tid)

    def context(tid):
        return {"teacher_id": tid, **{k: _text(target_rows[tid], k)
                for k in ("name", "department", "email", "title", "profile_url")},
                "current_binding_count": binding_counts[tid]}

    by_target, seen = defaultdict(list), set()
    conflict_flags = {"different_nonempty_person_identifiers_require_exact_review",
                      "source_identifier_has_other_legacy_owners",
                      "different_published_cjk_names_require_exact_review"}
    for result in nominations["records"]:
        selector = result["source_selector"]
        key = selector["file"], selector["row"]
        if key not in source_rows or key in seen:
            raise CandidateInputError("nominations must cover each supplied physical source exactly once")
        source = source_rows[key]; seen.add(key)
        if any(source[k] != selector[k] for k in ("source_key", "raw_digest")):
            raise CandidateInputError("nomination source guards differ from source input")
        owner = natural_keys.get((source["namespace"], "profile", source["relation_key"], source["context_digest"]))
        candidate_ids = [c["teacher_id"] for c in result["candidates"]]
        if len(set(candidate_ids)) != len(candidate_ids) or set(candidate_ids) - target_rows.keys():
            raise CandidateInputError("nomination candidate IDs are duplicate or absent")
        for candidate in result["candidates"]:
            tid = candidate["teacher_id"]
            if tid in bound:
                continue
            conflicts = sorted(conflict_flags.intersection(candidate["review_flags"]))
            if owner:
                conflicts.append("candidate_source_context_already_bound_to_another_UUID")
            rivals = [other for other in exact_names[strict_tokens(target_rows[tid]["name"])] if other != tid]
            nominated_rivals = sorted(set(rivals).intersection(candidate_ids))
            unique_equal = [kind for kind in candidate["equal_identifiers"]
                if [x["teacher_id"] for x in candidate["all_target_identifier_owner_contexts"].get(kind, [])] == [tid]]
            if nominated_rivals and not unique_equal:
                conflicts.append("target_identity_competition_exact_full_name")
            by_target[tid].append({"source_selector": selector,
                "source_url": result["source_url"], "source_role_category": source.get("role_category", ""),
                "source_identifiers": result["source_identifiers"], "source_candidate_ids": candidate_ids,
                "source_current_bindings": ([] if owner is None else [{"id": owner["id"],
                    "teacher_id": owner["teacher_id"], "method": owner.get("evidence", {}).get("method")}]),
                "candidate_evidence": candidate,
                "source_identifier_collisions": result["source_identifier_collisions"],
                "exact_full_name_competitors": [context(other) for other in sorted(rivals)],
                "nominated_exact_full_name_competitor_ids": nominated_rivals,
                "blocking_conflicts_for_research": conflicts})
    if seen != set(source_rows):
        raise CandidateInputError("nominations omit supplied sources")
    reasons = {
        "nonstandard_record": "Literal placeholder, combined-label marker, underscore or embedded course label. Provisional shape triage only; may contain a real name. Original names and candidates are retained; do not delete or assert nonhuman identity.",
        "no_reliable_candidate": "No nomination under the supplied bounded rules and prior research. This does not establish departure, absence from the website, or impossibility of matching.",
        "identity_conflict": "Every candidate has a concrete competing binding, identifier/CJK contradiction, or unresolved exact-full-name UUID competition. This is not a conclusion that two UUIDs are the same or different people.",
        "candidate_missing_bridge": "At least one candidate has no detected concrete ownership/identity competition. Independent official continuity evidence and counterevidence review remain necessary.",
    }
    records = []
    for tid in sorted(target_rows.keys() - bound):
        row = target_rows[tid]; candidates = by_target[tid]
        flags = shape_flags(row["name"])
        category = ("nonstandard_record" if flags else
            "no_reliable_candidate" if not candidates else
            "identity_conflict" if all(c["blocking_conflicts_for_research"] for c in candidates) else
            "candidate_missing_bridge")
        records.append({"teacher_id": tid, "current_context": context(tid),
            "origin": "old_course_created" if tid in origin_ids else "other_existing_teacher",
            "classification": category, "classification_is_provisional": True, "reason": reasons[category],
            "shape_flags": flags,
            "candidate_physical_rows": len(candidates),
            "candidate_source_contexts": len({c["source_selector"]["source_key"] for c in candidates}),
            "candidates": candidates, "identity_approved": False, "apply_allowed": False})
    counts = Counter(r["classification"] for r in records)
    return {"version": 1, "kind": "target_centric_unbound_teacher_research_not_approval",
        "apply_allowed": False, "input_provenance": provenance or {},
        "scope": "Exactly one record per unbound UUID. All supplied source rows, including bound contexts, participate. Names, departments and unique nominations never approve an identity.",
        "summary": {"teacher_rows": len(target_rows), "bound_UUIDs": len(bound), "unbound_UUIDs": len(records),
            "source_rows": len(source_rows), "source_contexts": nominations["summary"]["source_contexts"],
            "reviewed_alias_rows": nominations["summary"]["reviewed_alias_rows_used"],
            "classification_counts": {key: counts[key] for key in ("confirmed_for_review", "candidate_missing_bridge",
                "identity_conflict", "nonstandard_record", "no_reliable_candidate")},
            "origin_counts": dict(sorted(Counter(r["origin"] for r in records).items())),
            "unbound_with_any_candidates": sum(bool(r["candidates"]) for r in records),
            "unbound_course_created_with_any_candidates": sum(r["origin"] == "old_course_created" and bool(r["candidates"]) for r in records),
            "identity_approvals": 0, "database_writes": 0}, "records": records}


def _load(path):
    raw = Path(path).read_bytes()
    return json.loads(raw), {"path": str(Path(path).resolve()), "sha256": hashlib.sha256(raw).hexdigest()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--teachers", required=True, type=Path)
    parser.add_argument("--sources", required=True, action="append", type=Path)
    parser.add_argument("--aliases", action="append", default=[], type=Path)
    parser.add_argument("--bindings", type=Path, help="Classify every unbound UUID using the actual complete binding snapshot")
    parser.add_argument("--course-created-teachers", type=Path, help="Frozen Teacher origin inventory, not an identity proof")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        target_doc, target_provenance = _load(args.teachers)
        source_rows, source_provenance, aliases, alias_provenance = [], [], [], []
        for path in args.sources:
            document, provenance = _load(path)
            source_rows.extend(_rows(document, "sources")); source_provenance.append(provenance)
        for path in args.aliases:
            document, provenance = _load(path)
            aliases.extend(_rows(document, "aliases")); alias_provenance.append(provenance)
        result = nominate(_rows(target_doc, "teachers"), source_rows, aliases,
            provenance={"teachers": target_provenance, "sources": source_provenance,
                        "reviewed_alias_inputs": alias_provenance})
        if args.course_created_teachers and not args.bindings:
            raise CandidateInputError("--course-created-teachers requires --bindings")
        if args.bindings:
            binding_doc, binding_provenance = _load(args.bindings)
            origin_ids, origin_provenance = [], None
            if args.course_created_teachers:
                origin_doc, origin_provenance = _load(args.course_created_teachers)
                origin_ids = [row.get("id", row.get("pk")) for row in _rows(origin_doc, "teachers")]
            result = classify_unbound(_rows(target_doc, "teachers"), source_rows, result,
                _rows(binding_doc, "bindings"), course_created_ids=origin_ids,
                provenance={**result["input_provenance"], "bindings": binding_provenance,
                            "course_created_teachers": origin_provenance})
        # Exclusive creation prevents overwriting sealed evidence or inputs.
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")
    except (CandidateInputError, ValueError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(result["summary"], ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
