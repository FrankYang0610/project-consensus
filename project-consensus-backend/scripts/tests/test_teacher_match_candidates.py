"""Offline research nomination is never a data migration or identity approval."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from scripts import teacher_match_candidates as candidates


def teacher(name="Prof. Xiao-lin DEMO", *, tid="old-a", email="x.demo@example.org", **kwargs):
    return {"id": tid, "name": name, "email": email, "department": "Preserved old department", **kwargs}


def source(name="Xiaolin DEMO", *, row=0, prior=(), **kwargs):
    return {"file": "teachers/DEPT.json", "row": row, "source_key": f"{row+1:064x}",
            "raw_digest": f"{row+100:064x}", "name": name, "department": "Published department",
            "identifiers": {}, "candidates": list(prior), **kwargs}


class CandidateNominationTests(unittest.TestCase):
    def result(self, teachers, sources, aliases=()):
        return candidates.nominate(teachers, sources, aliases)

    def test_latin_cjk_removal_and_compact_tokens_nominate_only(self):
        result = self.result([teacher()], [source("Xiaolin DEMO 范小林")])
        candidate = result["records"][0]["candidates"][0]
        self.assertTrue(any(x["rule"] == "compact_tokens" for x in candidate["matches"]))
        self.assertFalse(candidate["identity_approved"])
        self.assertFalse(result["apply_allowed"])
        self.assertEqual(result["summary"]["bindings_applied"], 0)

    def test_initials_need_actual_single_letter_and_complete_anchor(self):
        result = self.result([teacher("John Paul SMITH")], [source("J. P. Smith")])
        self.assertEqual(result["summary"]["new_initial_only_rows"], 1)
        self.assertEqual(result["records"][0]["candidate_count"], 1)

    def test_full_names_with_same_initials_are_not_initial_matches(self):
        result = self.result([teacher("John Paul SMITH")], [source("James Peter SMITH")])
        self.assertEqual(result["records"][0]["candidate_count"], 0)

    def test_embedded_apostrophe_prefix_is_not_an_initial(self):
        for apostrophe in ("'", "’"):
            pairs = ((f"O{apostrophe}SAMPLE Mary May", "ORCHARD Mary Diana"),
                     (f"O{apostrophe}SAMPLE Mary May", "ORCHARD Mary Diana Mary"),
                     (f"Raymond O{apostrophe}SAMPLE", f"Richard O{apostrophe}SAMPLE"))
            for left, right in pairs:
                for published, old in ((left, right), (right, left)):
                    with self.subTest(published=published, old=old):
                        result = self.result([teacher(old)], [source(published)])
                        self.assertEqual(result["records"][0]["candidate_count"], 0)

    def test_initials_do_not_discard_different_complete_words(self):
        pairs = (("J Robert Smith", "John Richard Smith"),
                 ("Smith Robert J", "Richard Smith John"),
                 ("John A A Smith", "Joseph Alice Andrew Smith"))
        for left, right in pairs:
            for published, old in ((left, right), (right, left)):
                with self.subTest(published=published, old=old):
                    result = self.result([teacher(old)], [source(published)])
                    self.assertEqual(result["records"][0]["candidate_count"], 0)

    def test_genuine_initials_keep_complete_words_in_any_order(self):
        pairs = (("J P Smith", "John Paul Smith"),
                 ("Smith P J", "Paul Smith John"),
                 ("J Robert Smith", "John Robert Smith"),
                 ("John P Smith", "J Paul Smith"),
                 ("John J Smith", "J Joseph Smith"),
                 ("R O'SAMPLE", "Raymond O’SAMPLE"),
                 ("J A A Smith", "John Alice Andrew Smith"))
        for left, right in pairs:
            for published, old in ((left, right), (right, left)):
                with self.subTest(published=published, old=old):
                    result = self.result([teacher(old)], [source(published)])
                    self.assertEqual(result["records"][0]["candidate_count"], 1)
                    self.assertEqual({m["rule"] for m in result["records"][0]["candidates"][0]["matches"]},
                                     {"explicit_initials"})

    def test_initials_preserve_repeated_token_counts(self):
        for published, old in (("J A Smith", "John Alice Andrew Smith"),
                               ("J A A Smith", "John Alice Smith")):
            with self.subTest(published=published, old=old):
                result = self.result([teacher(old)], [source(published)])
                self.assertEqual(result["records"][0]["candidate_count"], 0)

    def test_apostrophe_initial_guard_preserves_other_name_rules(self):
        result = self.result([teacher("O'SAMPLE Mary May")], [source("O’SAMPLE Mary May")])
        matches = result["records"][0]["candidates"][0]["matches"]
        self.assertEqual({m["rule"] for m in matches}, {"strict_tokens", "latin_tokens", "compact_tokens"})

    def test_initial_rejection_preserves_strong_identifier_and_prior_candidates(self):
        result = self.result([teacher("John Richard Smith")],
            [source("J Robert Smith", prior=["old-a"], identifiers={"email": "x.demo@example.org"})])
        candidate = result["records"][0]["candidates"][0]
        self.assertEqual({m["rule"] for m in candidate["matches"]}, {"strong_identifier", "prior_candidate"})
        self.assertFalse(candidate["identity_approved"])
        self.assertFalse(candidate["apply_allowed"])

    def test_short_surname_plus_initial_is_not_a_useful_anchor(self):
        result = self.result([teacher("Li John")], [source("Li J")])
        self.assertEqual(result["records"][0]["candidate_count"], 0)

    def test_uppercase_surname_is_not_expanded_into_initials(self):
        result = self.result([teacher("John Paul SMITH")], [source("JP SMITH")])
        self.assertEqual(result["records"][0]["candidate_count"], 0)

    def test_hon_is_preserved_as_actual_name(self):
        self.assertEqual(candidates.latin_words("Dr. Wan Hon"), ("wan", "hon"))
        result = self.result([teacher("Wan Hon")], [source("Wan")])
        self.assertEqual(result["records"][0]["candidate_count"], 0)

    def test_parenthetical_department_does_not_turn_into_an_alias(self):
        result = self.result([teacher("LEE Example")], [source("Prof LEE Example (LST)")])
        self.assertEqual(result["records"][0]["candidate_count"], 0)

    def test_role_parentheses_are_candidates_but_stay_guarded(self):
        result = self.result([teacher("LEE Example")], [source("Prof LEE Example (retired)")])
        self.assertEqual(result["records"][0]["candidate_count"], 1)
        self.assertIn("parenthetical_qualifier_preserved_not_an_approved_alias",
                      result["records"][0]["candidates"][0]["review_flags"])

    def test_different_nonempty_email_and_orcid_remain_conflicts(self):
        result = self.result([teacher(orcid_id="0000-0000-0000-0001")],
            [source(identifiers={"email": "other@polyu.edu.hk", "orcid": "0000-0000-0000-0002"})])
        candidate = result["records"][0]["candidates"][0]
        self.assertEqual({x["kind"] for x in candidate["differing_nonempty_identifiers"]}, {"email", "orcid"})
        self.assertIn("different_nonempty_person_identifiers_require_exact_review", candidate["review_flags"])
        self.assertFalse(candidate["apply_allowed"])

    def test_same_name_two_people_preserves_both_uuids_and_contexts(self):
        result = self.result([teacher(tid="old-b", email="b@polyu.edu.hk"), teacher()], [source()])
        self.assertEqual(result["summary"]["zero_to_multiple_candidate_rows"], 1)
        self.assertEqual([x["teacher_id"] for x in result["records"][0]["candidates"]], ["old-a", "old-b"])

    def test_duplicate_identifier_lists_every_owner_context(self):
        rows = [teacher(tid="old-a"), teacher(tid="old-b", department="Another department")]
        result = self.result(rows, [source(identifiers={"email": "x.demo@example.org"})])
        for candidate in result["records"][0]["candidates"]:
            owners = candidate["all_target_identifier_owner_contexts"]["email"]
            self.assertEqual([x["teacher_id"] for x in owners], ["old-a", "old-b"])
            self.assertIn("source_identifier_has_other_legacy_owners", candidate["review_flags"])

    def test_different_chinese_names_are_not_erased_by_latin_match(self):
        result = self.result([teacher("Xiaolin Demo 范小林")], [source("Xiaolin Demo 范晓林")])
        candidate = result["records"][0]["candidates"][0]
        self.assertIn("different_published_cjk_names_require_exact_review", candidate["review_flags"])
        self.assertEqual(candidate["expected_existing_context"]["name"], "Xiaolin Demo 范小林")

    def test_placeholder_cannot_match_placeholder_by_name(self):
        for name in ("Unknown", "Vacant", "Department Staff", "N/A", "A & B"):
            with self.subTest(name=name):
                result = self.result([teacher(name)], [source(name)])
                self.assertEqual(result["records"][0]["candidate_count"], 0)

    def test_placeholder_strong_identifier_still_requires_research(self):
        result = self.result([teacher("Unknown")], [source("Unknown", identifiers={"email": "x.demo@example.org"})])
        self.assertIn("placeholder_institution_or_combined_name", result["records"][0]["candidates"][0]["review_flags"])

    def test_unique_email_nominates_alias_without_approving(self):
        result = self.result([teacher()], [source("An unrelated published name", identifiers={"email": "X.DEMO@EXAMPLE.ORG"})])
        candidate = result["records"][0]["candidates"][0]
        self.assertEqual(candidate["equal_identifiers"], ["email"])
        self.assertFalse(candidate["identity_approved"])

    def test_reference_and_roster_urls_do_not_become_person_identity(self):
        for url in ("https://example.com/person/xiaolin-demo", "https://www.polyu.edu.hk/ama/people/academic-staff/"):
            with self.subTest(url=url):
                result = self.result([teacher(profile_url=url)],
                    [source("Different Person", identifiers={"profile_url": url})])
                self.assertEqual(result["records"][0]["candidate_count"], 0)
                self.assertEqual(result["records"][0]["invalid_literal_identifiers"][0]["reason"],
                                 "reference_not_automatic_person_identity")

    def test_official_person_profile_only_nominates_and_keeps_url_path(self):
        url = "https://www.polyu.edu.hk/ama/people/academic-staff/Xiaolin-Demo/"
        result = self.result([teacher(profile_url=url)],
            [source("Different Alias", identifiers={"profile_url": url})])
        self.assertEqual(result["records"][0]["candidate_count"], 1)
        self.assertEqual(result["records"][0]["candidates"][0]["target_identifiers"]["profile_url"], url.rstrip("/"))
        self.assertFalse(result["records"][0]["candidates"][0]["apply_allowed"])

    def test_array_zero_and_historical_category_zero_are_separate_counts(self):
        raw = [source(report_category="no_existing_teacher_candidate"), source(row=1, report_category="identifier_collision")]
        result = self.result([teacher()], raw)
        self.assertEqual(result["summary"]["prior_zero_candidate_rows"], 2)
        self.assertEqual(result["summary"]["previous_no_existing_teacher_candidate_category_rows"], 1)

    def test_extra_identity_rows_do_not_inflate_zero_to_one_transition(self):
        identity_row = source(row=1)
        identity_row.pop("candidates")
        result = self.result([teacher()], [source(), identity_row])
        self.assertEqual(result["summary"]["provided_source_physical_rows"], 2)
        self.assertEqual(result["summary"]["prior_zero_candidate_rows"], 1)
        self.assertEqual(result["summary"]["zero_to_one_candidate_rows"], 1)
        self.assertEqual(result["summary"]["source_rows_without_prior_candidate_baseline"], 1)

    def test_malformed_email_is_not_an_identity_key(self):
        result = self.result([teacher(email="a@polyu.edu.hk@polyu.edu.hk")],
                             [source("Unrelated Person", identifiers={"email": "a@polyu.edu.hk@polyu.edu.hk"})])
        self.assertEqual(result["records"][0]["candidate_count"], 0)
        self.assertEqual(result["records"][0]["invalid_literal_identifiers"][0]["kind"], "email")

    def test_source_collision_and_published_global_guard_are_retained(self):
        rows = [source("Xiaolin DEMO", identifiers={"email": "x.demo@example.org"}),
                source("Other Person", row=1, identifiers={"email": "x.demo@example.org"})]
        result = self.result([teacher()], rows)
        self.assertEqual(len(result["records"][0]["source_identifier_collisions"]), 1)
        subset = deepcopy(rows[0]); subset["source_identifier_collisions"] = [{"kind": "orcid", "value": "kept-as-reported"}]
        result = self.result([teacher()], [subset])
        self.assertEqual(result["records"][0]["reported_source_identifier_collisions"], subset["source_identifier_collisions"])

    def test_source_raw_names_cannot_self_authorize_aliases(self):
        first = source("Different Alias", teacher_id="old-a", source={"name": "Different Alias"},
                       identity_evidence={"method": "unique_strong_identifier"})
        result = self.result([teacher()], [source("Different Alias")], [first])
        self.assertEqual(result["records"][0]["candidate_count"], 0)
        self.assertEqual(result["summary"]["alias_rows_skipped"], {"not_explicitly_reviewed_identity": 1})

    def test_reviewed_alias_has_original_exact_guard_and_reason(self):
        alias = source("Different Alias", teacher_id="old-a", source={"name": "Different Alias", "source_url": "https://www.polyu.edu.hk/example"})
        alias["identity_evidence"] = {"method": "reviewed", "source_key": alias["source_key"],
                                     "raw_digest": alias["raw_digest"], "review_reason": "Exact previous reviewed identity."}
        result = self.result([teacher()], [source("Different Alias", row=2)], [alias])
        basis = result["records"][0]["candidates"][0]["matches"][0]["name_basis"]
        self.assertEqual(basis["kind"], "previously_reviewed_source_alias")
        self.assertEqual(basis["source_selector"]["raw_digest"], alias["raw_digest"])
        alias["identity_evidence"]["raw_digest"] = "f" * 64
        with self.assertRaises(candidates.CandidateInputError):
            self.result([teacher()], [source()], [alias])

    def test_selectors_are_exact_and_inputs_do_not_change(self):
        old, raw = [teacher()], [source(prior=["old-a"])]
        old_copy, raw_copy = deepcopy(old), deepcopy(raw)
        result = self.result(old, raw)
        selector = result["records"][0]["source_selector"]
        self.assertEqual({key: selector[key] for key in ("file", "row", "source_key", "raw_digest")},
                         {key: raw[0][key] for key in ("file", "row", "source_key", "raw_digest")})
        self.assertEqual(old, old_copy); self.assertEqual(raw, raw_copy)

    def test_repeated_and_reordered_input_is_deterministic(self):
        old = [teacher(tid="old-b"), teacher(tid="old-a")]
        raw = [source(row=2), source(row=1)]
        self.assertEqual(self.result(old, raw), self.result(list(reversed(old)), list(reversed(raw))))
        self.assertEqual(self.result(old, raw), self.result(old, raw))

    def test_duplicate_occurrence_with_changed_guard_fails(self):
        changed = source(); changed["raw_digest"] = "f" * 64
        with self.assertRaises(candidates.CandidateInputError):
            self.result([teacher()], [source(), changed])

    def test_duplicate_teachers_missing_targets_and_bad_selectors_fail(self):
        for old, raw in (([teacher(), teacher()], [source()]),
                         ([teacher()], [source(prior=["missing"])]),
                         ([teacher()], [{**source(), "row": True}]),
                         ([teacher()], [{**source(), "source_key": "bad"}])):
            with self.subTest(old=old, raw=raw), self.assertRaises(candidates.CandidateInputError):
                self.result(old, raw)

    def test_plan_nested_and_fixture_inputs_are_supported(self):
        self.assertEqual(candidates._rows({"payload": {"deferred": [source()]}}, "sources"), [source()])
        self.assertEqual(candidates._rows({"records": [source()]}, "sources"), [source()])
        fixture = {"pk": "old-a", "fields": {k: v for k, v in teacher().items() if k != "id"}}
        self.assertEqual(self.result([fixture], [source()])["records"][0]["candidate_count"], 1)

    def test_cli_hashes_inputs_and_refuses_overwrite_without_network_or_db(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old, raw, output = root / "old.json", root / "raw.json", root / "out.json"
            old.write_text(json.dumps([teacher()])); raw.write_text(json.dumps({"records": [source()]}))
            args = ["--teachers", str(old), "--sources", str(raw), "--output", str(output)]
            with mock.patch("builtins.print"):
                self.assertEqual(candidates.main(args), 0)
            result = json.loads(output.read_text())
            self.assertEqual(result["input_provenance"]["teachers"]["sha256"], hashlib.sha256(old.read_bytes()).hexdigest())
            before = output.read_bytes()
            with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
                candidates.main(args)
            self.assertEqual(output.read_bytes(), before)


class TargetClassificationTests(unittest.TestCase):
    def src(self, name="Xiaolin DEMO", *, row=0, **kwargs):
        return source(name, row=row, namespace="polyu", relation_key=f"name:{row}",
                      context_digest=f"{row+200:064x}", **kwargs)

    def binding(self, tid="old-a", *, row=0, bid="binding-a"):
        return {"id": bid, "teacher_id": tid, "namespace": "polyu", "binding_kind": "profile",
                "relation_key": f"name:{row}", "context_digest": f"{row+200:064x}",
                "evidence": {"method": "reviewed"}}

    def classify(self, teachers, sources, bindings=(), origins=()):
        nominees = candidates.nominate(teachers, sources)
        return candidates.classify_unbound(teachers, sources, nominees, bindings, course_created_ids=origins)

    def test_exactly_one_record_per_unbound_uuid_not_per_source(self):
        teachers = [teacher(tid="a"), teacher("Another Person", tid="b"), teacher("Absent Person", tid="c")]
        result = self.classify(teachers, [self.src(), self.src(row=1)], [self.binding("b", row=9)])
        self.assertEqual([r["teacher_id"] for r in result["records"]], ["a", "c"])
        self.assertEqual(result["records"][0]["candidate_physical_rows"], 2)
        self.assertEqual(result["summary"]["unbound_UUIDs"], 2)
        self.assertEqual(result["summary"]["classification_counts"]["confirmed_for_review"], 0)

    def test_strong_id_and_unique_name_never_approve(self):
        result = self.classify([teacher()], [self.src(identifiers={"email": "x.demo@example.org"})])
        row = result["records"][0]
        self.assertEqual(row["classification"], "candidate_missing_bridge")
        self.assertFalse(row["identity_approved"])
        self.assertFalse(row["apply_allowed"])

    def test_bound_source_is_retained_as_a_competing_owner(self):
        teachers = [teacher(tid="a", email=""), teacher("Different Person", tid="b", email="")]
        result = self.classify(teachers, [self.src()], [self.binding("b")])
        row = result["records"][0]
        self.assertEqual(row["classification"], "identity_conflict")
        self.assertEqual(row["candidates"][0]["source_current_bindings"][0]["teacher_id"], "b")

    def test_equal_full_name_two_uuid_competition_is_explicit(self):
        teachers = [teacher("Prof. Clara SAMPLE-EXAMPLE", tid=t, email="", title="Professor") for t in ("a", "b")]
        rows = self.classify(teachers, [self.src("Clara SAMPLE-EXAMPLE")])["records"]
        self.assertEqual([r["classification"] for r in rows], ["identity_conflict"] * 2)
        rival = rows[0]["candidates"][0]["exact_full_name_competitors"][0]
        self.assertEqual((rival["teacher_id"], rival["title"]), ("b", "Professor"))

    def test_broad_initial_candidates_alone_are_not_identity_conflicts(self):
        teachers = [teacher("John Smith", tid="a", email=""), teacher("Jane Smith", tid="b", email="")]
        result = self.classify(teachers, [self.src("J. Smith")])
        self.assertEqual([r["classification"] for r in result["records"]], ["candidate_missing_bridge"] * 2)
        self.assertTrue(all(not r["candidates"][0]["exact_full_name_competitors"] for r in result["records"]))

    def test_identical_display_names_with_initials_still_compete(self):
        teachers = [teacher("Prof. E. Mira SAMPLE", tid=t, email="", title="Professor")
                    for t in ("a", "b")]
        rows = self.classify(teachers, [self.src("E. Mira SAMPLE")])["records"]
        self.assertEqual([r["classification"] for r in rows], ["identity_conflict"] * 2)
        self.assertEqual(rows[0]["candidates"][0]["nominated_exact_full_name_competitor_ids"], ["b"])
        self.assertFalse(any(r["identity_approved"] for r in rows))

    def test_initials_competition_keeps_strict_complete_label_comparison(self):
        teachers = [teacher("Prof. E. Mira SAMPLE", tid="a", email=""),
                    teacher("SAMPLE, Mira E", tid="b", email=""),
                    teacher("SAMPLE Emilia Mira", tid="c", email="")]
        rows = self.classify(teachers, [self.src("E. Mira SAMPLE")])["records"]
        a = next(r for r in rows if r["teacher_id"] == "a")
        self.assertEqual([r["teacher_id"] for r in a["candidates"][0]["exact_full_name_competitors"]], ["b"])
        c = next(r for r in rows if r["teacher_id"] == "c")
        self.assertEqual(c["classification"], "candidate_missing_bridge")
        self.assertFalse(c["candidates"][0]["exact_full_name_competitors"])

    def test_initial_only_labels_do_not_establish_exact_person_competition(self):
        teachers = [teacher("J. S.", tid=t, email="") for t in ("a", "b")]
        rows = self.classify(teachers, [self.src("J. S.")])["records"]
        self.assertEqual([r["classification"] for r in rows], ["candidate_missing_bridge"] * 2)
        self.assertTrue(all(not r["candidates"][0]["exact_full_name_competitors"] for r in rows))

    def test_unique_strong_id_distinguishes_identical_initial_labels_without_approval(self):
        teachers = [teacher("E. Mira SAMPLE", tid="a", email="one@polyu.edu.hk"),
                    teacher("E. Mira SAMPLE", tid="b", email="two@polyu.edu.hk")]
        rows = self.classify(teachers, [self.src("E. Mira SAMPLE", identifiers={"email": "one@polyu.edu.hk"})])["records"]
        self.assertEqual([r["classification"] for r in rows], ["candidate_missing_bridge", "identity_conflict"])
        self.assertFalse(any(r["identity_approved"] for r in rows))

    def test_unique_identifier_can_distinguish_same_name_but_not_approve(self):
        teachers = [teacher("John Smith", tid="a", email="a@polyu.edu.hk"),
                    teacher("John Smith", tid="b", email="b@polyu.edu.hk")]
        rows = self.classify(teachers, [self.src("John Smith", identifiers={"email": "a@polyu.edu.hk"})])["records"]
        self.assertEqual([r["classification"] for r in rows], ["candidate_missing_bridge", "identity_conflict"])
        self.assertFalse(rows[0]["identity_approved"])

    def test_clean_alternative_retains_conflicting_candidate_without_global_block(self):
        teachers = [teacher(tid="a"), teacher("Different Person", tid="b", email="other@polyu.edu.hk")]
        rows = self.classify(teachers, [self.src(row=0), self.src(row=1, identifiers={"email": "other@polyu.edu.hk"})])["records"]
        row = next(r for r in rows if r["teacher_id"] == "a")
        self.assertEqual(row["classification"], "candidate_missing_bridge")
        self.assertTrue(row["candidates"][1]["blocking_conflicts_for_research"])

    def test_origin_uses_inventory_never_empty_email(self):
        result = self.classify([teacher(tid="a", email=""), teacher("No Match", tid="b", email="")], [], origins=["a"])
        self.assertEqual([r["origin"] for r in result["records"]], ["old_course_created", "other_existing_teacher"])

    def test_nonstandard_classification_is_provisional_and_preserves_candidates(self):
        row = self.classify([teacher("HEC staff Mira Sample")],
            [self.src("Mira Sample", identifiers={"email": "x.demo@example.org"})])["records"][0]
        self.assertEqual(row["classification"], "nonstandard_record")
        self.assertTrue(row["classification_is_provisional"])
        self.assertEqual(row["candidate_physical_rows"], 1)

    def test_explicit_not_applicable_is_shape_only_not_name_repair(self):
        name = "Not Applicable SAMPLE MORA"
        row = self.classify([teacher(name)], [self.src(name)])["records"][0]
        self.assertEqual(row["current_context"]["name"], name)
        self.assertEqual(row["classification"], "nonstandard_record")
        self.assertIn("explicit_not_applicable_placeholder", row["shape_flags"])
        self.assertEqual(row["candidate_physical_rows"], 1)
        self.assertEqual(row["candidates"][0]["source_selector"]["name"], name)

    def test_embedded_course_labels_are_flagged_without_stripping_names(self):
        for name in ("DEMO Mary_VL_ABC2201", "ABC1A01P_DEMO Mira"):
            with self.subTest(name=name):
                row = self.classify([teacher(name)], [])["records"][0]
                self.assertEqual(row["classification"], "nonstandard_record")
                self.assertEqual(row["current_context"]["name"], name)
                self.assertEqual(row["shape_flags"], ["underscore_label", "embedded_course_code_with_underscore"])

    def test_shape_triage_does_not_infer_from_word_count_or_legal_hyphen(self):
        for name in ("Clara SAMPLE-EXAMPLE", "Andrew John Example", "Maria del Carmen Sample Mora", "Nottingham Applicableton"):
            with self.subTest(name=name):
                self.assertEqual(candidates.shape_flags(name), [])

    def test_shape_flags_keep_concrete_source_owner_conflicts(self):
        name = "ABC1A01P_DEMO Mira"
        teachers = [teacher(name, tid="a", email=""), teacher("Other Person", tid="b", email="")]
        row = self.classify(teachers, [self.src(name)], [self.binding("b")])["records"][0]
        self.assertEqual(row["classification"], "nonstandard_record")
        self.assertIn("candidate_source_context_already_bound_to_another_UUID", row["candidates"][0]["blocking_conflicts_for_research"])
        self.assertFalse(row["identity_approved"])

    def test_different_cjk_is_recorded_as_counterevidence(self):
        row = self.classify([teacher("John Smith 張三")], [self.src("John Smith 李四")])["records"][0]
        self.assertEqual(row["classification"], "identity_conflict")

    def test_incomplete_nominations_and_changed_source_guards_reject(self):
        teachers, sources = [teacher()], [self.src()]
        nom = candidates.nominate(teachers, sources)
        for bad in (dict(nom, records=[]), deepcopy(nom)):
            if bad["records"]:
                bad["records"][0]["source_selector"]["raw_digest"] = "0" * 64
            with self.assertRaises(candidates.CandidateInputError):
                candidates.classify_unbound(teachers, sources, bad, [])

    def test_invalid_binding_and_origin_ownership_reject(self):
        teachers, sources = [teacher()], [self.src()]
        for bindings in ([self.binding("absent")], [self.binding(), self.binding(bid="different-id")]):
            with self.assertRaises(candidates.CandidateInputError):
                self.classify(teachers, sources, bindings)
        for origins in (["absent"], ["old-a", "old-a"]):
            with self.assertRaises(candidates.CandidateInputError):
                self.classify(teachers, sources, origins=origins)

    def test_prior_research_keeps_reference_not_reviewed_alias_status(self):
        ref = {"path": "prior-research.json", "sha256": "1" * 64, "locator": "records[2]"}
        result = self.classify([teacher("Andrew John Example", email="")],
            [self.src("Andrew Example", prior=["old-a"], prior_candidate_references={"old-a": [ref]})])
        match = result["records"][0]["candidates"][0]["candidate_evidence"]["matches"][0]
        self.assertEqual(match, {"rule": "prior_candidate", "references": [ref]})
        self.assertFalse(result["records"][0]["identity_approved"])
        with self.assertRaises(candidates.CandidateInputError):
            candidates.nominate([teacher()], [self.src(prior_candidate_references={"old-a": [ref]})])

    def test_target_mode_is_deterministic_and_does_not_mutate_inputs(self):
        teachers = [teacher(tid="a"), teacher("Jane Smith", tid="b", email="")]
        sources = [self.src(), self.src("Jane Smith", row=1)]
        original = deepcopy((teachers, sources))
        first = self.classify(teachers, sources)
        second = self.classify(list(reversed(teachers)), list(reversed(sources)))
        self.assertEqual(first, second)
        self.assertEqual((teachers, sources), original)

    def test_target_cli_reads_only_declared_files_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            docs = {"teachers": [teacher()], "sources": [self.src()], "bindings": [],
                    "origins": {"teachers": [teacher()]}}
            for name, document in docs.items():
                (root / f"{name}.json").write_text(json.dumps(document))
            output = root / "output.json"
            args = ["--teachers", str(root / "teachers.json"), "--sources", str(root / "sources.json"),
                    "--bindings", str(root / "bindings.json"), "--course-created-teachers", str(root / "origins.json"),
                    "--output", str(output)]
            with mock.patch("builtins.print"), mock.patch("socket.socket", side_effect=AssertionError("network")), \
                    mock.patch("subprocess.Popen", side_effect=AssertionError("external process")):
                self.assertEqual(candidates.main(args), 0)
            self.assertEqual(json.loads(output.read_text())["summary"]["unbound_UUIDs"], 1)
            before = output.read_bytes()
            with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
                candidates.main(args)
            self.assertEqual(before, output.read_bytes())


if __name__ == "__main__":
    unittest.main()
