"""Finite file provenance, with synthetic reviewed evidence and no live requests."""
from copy import deepcopy
import hashlib
import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, TestCase
from django.db import connections
from core.models import CatalogDatabaseIdentity, CatalogSyncChange, CatalogSyncRun
from courses.models import Course
from teachers.models import Teacher, TeacherSourceBinding
from teachers.services.teacher_legacy_course import CATALOG_FIELDS, FEATURE, NORMALIZER, load_historical_course_files, resolve_legacy_course
from teachers.services.teacher_review import prepare_reviewed_teacher_source
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, digest, load_teacher_source
from teachers.services.teacher_sync import build_teacher_plan, synchronize_teachers
from teachers.tests.test_teacher_sync import SourceMixin


class LegacyCourseFixtureMixin:
    def course_fixture(self, *, target=None, database="default", extra_rows=(), corroborating=None):
        root = Path(self.directory.name)
        values = {field: "" for field in CATALOG_FIELDS}
        values.update(name="EXAMPLE Rui", department="DEPARTMENT OF EXAMPLES", tags=[], languages=[], years_experience=None)
        self.course_target = target or Teacher.objects.using(database).create(**values)
        profile = "https://www.polyu.edu.hk/mm/people/research-students/rui-example/"
        cv = "https://www.polyu.edu.hk/mm/-/media/cv-rui-example.pdf"
        source = self.source([{"name": "Ms Rui EXAMPLE", "department": "Department of Examples", "profile_url": profile,
                               "title": "Modern title must stay in source evidence"}, *extra_rows])
        record = source.records[0]
        raw_rows, selectors, claims = [], [], []
        parser = importlib.import_module("courses.migrations.0002_import_courses_from_database")
        for index, (code, term) in enumerate((("MM1001", "20251"), ("MM1002", "20242"))):
            raw = {"subject_code": code, "yearsem_value": term, "subject_title": "Synthetic reviewed subject",
                   "subject_offering_department": values["department"], "details": {
                       "teaching_staff_classes": [{"main_type": "LEC", "main_staff": ["MAIN Teacher"], "staff": ["MAIN Teacher", "EXAMPLE, Rui"]}],
                       "teaching_staff_all": ["MAIN Teacher", "EXAMPLE, Rui"]}}
            raw_rows.append({"original_row": index + 10, "raw_digest": digest(raw), "record": raw})
            selectors.append({"file": "historical/subset.json", "row": index + 10, "raw_digest": digest(raw),
                              "subject_code": code, "yearsem_value": term, "teacher_sets_digest": digest(parser._extract_teacher_name_sets(raw))})
            year = int(term[:4])
            claims.append({"subject_code": code, "yearsem_value": term, "role": "Tutor", "page": 1,
                           "quote": f"Tutor of {code} Synthetic reviewed subject, {year}/{year + 1} Sem {term[-1]}"})
        def save(name, value):
            path = root / name;path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value) if not isinstance(value, str) else value)
            return hashlib.sha256(path.read_bytes()).hexdigest()
        audit_sha = save("audit.txt", "Synthetic independently reviewed full-parent/subset equality. No real teacher or live evidence.")
        subset_sha = save("historical/subset.json", {"version": 1, "records": raw_rows})
        parent = {"commit": "a" * 40, "sha256": "b" * 64, "records": 20}
        receipt = {"version": 1, "parent": parent, "subset": {"path": "historical/subset.json", "sha256": subset_sha, "records": 2},
                   "selectors": [{k: row[k] for k in ("original_row", "raw_digest")} for row in raw_rows],
                   "reviewer_kind": "agent_investigated", "review_reason": "Synthetic exact full-parent derivation audit.", "review_report_sha256": audit_sha}
        receipt_sha = save("historical/derivation.json", receipt)
        inventory = [{"path": "historical/subset.json", "sha256": subset_sha, "records": 2, "commit": parent["commit"],
                      "parent_sha256": parent["sha256"], "parent_records": 20,
                      "derivation_file": "historical/derivation.json", "derivation_sha256": receipt_sha}]
        evidence = []
        for name, url, excerpt in (("person.html", profile, f'Ms Rui EXAMPLE <a href="{cv}">Curriculum Vitae</a>'),
                                  ("cv.pdf", cv, "EXAMPLE, Rui. rui.new@connect.polyu.hk. " + "; ".join(claim["quote"] for claim in claims))):
            body_sha = save(name, excerpt)
            native_receipt = name + ".receipt.json"
            save(native_receipt, {"body_file": name, "body_sha256": body_sha})
            evidence.append({"source_url": url, "observed_at": "2026-10-29T00:00:00+00:00", "excerpt": excerpt,
                             "excerpt_sha256": hashlib.sha256(excerpt.encode()).hexdigest(), "reviewer_kind": "agent_investigated",
                             "body_file": name, "body_sha256": body_sha, "receipt_file": native_receipt, "document_page": 1})
        locator = {"normalizer": NORMALIZER, "name": values["name"], "department": values["department"], "selectors": selectors,
                   "corroborating_identifiers": corroborating or {"email": "rui.new@connect.polyu.hk"}, "proof": {
                       "kind": "reviewed_official_cv_teaching_continuity_v1", "identity_reason": "Explicit finite synthetic person-level continuity; never UUID creation or group attribution.",
                       "profile_evidence": {k: evidence[0][k] for k in ("source_url", "body_file", "body_sha256")},
                       "cv_evidence": {k: evidence[1][k] for k in ("source_url", "body_file", "body_sha256")},
                       "derivation_review": {"body_file": "audit.txt", "body_sha256": audit_sha}, "claims": claims}}
        selector = {key: getattr(record, key) for key in ("file", "row", "source_key", "raw_digest", "name", "department")}
        common = {"target_legacy_course": locator, "expected_existing_context": {k: values[k] for k in ("name", "email", "department")},
                  "source_selectors": [selector], "reason": "Reviewed file continuity, all profile values retained.", "evidence": evidence}
        decisions = [{"action": "identity_reuse", **deepcopy(common)}]
        for field in PROFILE_FIELDS:
            decisions.append({"action": "field_hold", "field": field, "before_value": values[field],
                              "observed_candidates": [{"file": record.file, "row": record.row, "raw_digest": record.raw_digest,
                                                       "values": record.conflicts.get(field, [record.fields[field]] if field in record.fields else [])}], **deepcopy(common)})
        self.course_values = values
        return source, {"version": 4, "source_manifest_sha256": source.manifest_sha256, "historical_course_files": inventory, "decisions": decisions}

    def course_records(self, review):
        return load_historical_course_files(review["historical_course_files"], Path(self.directory.name))[1]

    def prepare_course(self, source, review, *, database="default"):
        root = Path(self.directory.name);(root / "review.json").write_text(json.dumps(review))
        self.prepare_number = getattr(self, "prepare_number", 0) + 1
        result = prepare_reviewed_teacher_source(root / "manifest.json", root / "review.json", root / f"compiled-{self.prepare_number}", database=database)
        return load_teacher_source(result["manifest"])


class HistoricalCoursePureTests(LegacyCourseFixtureMixin, SourceMixin, SimpleTestCase):
    def fixture(self, **kwargs):
        target = SimpleNamespace(id="portable-synthetic", **{k: "" for k in CATALOG_FIELDS})
        target.name, target.department = "EXAMPLE Rui", "DEPARTMENT OF EXAMPLES"
        target.tags, target.languages, target.years_experience = [], [], None
        return self.course_fixture(target=target, **kwargs)

    def resolve(self, source, review, *, teachers=None, owners=None, bindings=()):
        return resolve_legacy_course(review["decisions"][0], records=self.course_records(review),
            teachers=teachers or {"portable-synthetic": self.course_target}, source_records=source.records,
            owners=owners or {}, bindings=bindings)

    def test_original_parser_membership_does_not_use_fuzzy_matcher_or_current_graph(self):
        source, review = self.fixture()
        module = importlib.import_module("courses.migrations.0002_import_courses_from_database")
        with mock.patch.object(module, "_match_teacher_by_name", side_effect=AssertionError("old matcher called")):
            target, state = self.resolve(source, review)
        self.assertEqual(target, "portable-synthetic")
        self.assertEqual(len(state["projection"]), 25)
        self.assertIn({"kind": "email", "value": "rui.new@connect.polyu.hk", "teacher_ids": []}, state["identifier_owners"])

    def test_subset_parent_receipt_path_count_and_hash_tampering_rejected(self):
        source, review = self.fixture()
        for change in ({"parent_records": 1}, {"records": True}, {"sha256": "0" * 64},
                       {"parent_sha256": "0" * 64}, {"path": "../subset.json"}, {"derivation_file": "historical/subset.json"}):
            altered = deepcopy(review);altered["historical_course_files"][0].update(change)
            with self.subTest(change=change), self.assertRaises(TeacherSyncError):self.course_records(altered)
        with self.assertRaises(TeacherSyncError):
            load_historical_course_files(review["historical_course_files"], Path(self.directory.name), reserved_paths=("HISTORICAL/SUBSET.JSON",))

    def test_wrong_raw_code_term_digest_or_teacher_combination_rejected(self):
        source, review = self.fixture()
        for field, value in (("row", True), ("raw_digest", "0" * 64), ("subject_code", "MM9999"),
                             ("yearsem_value", "20252"), ("teacher_sets_digest", "0" * 64)):
            changed = deepcopy(review);changed["decisions"][0]["target_legacy_course"]["selectors"][0][field] = value
            with self.subTest(field=field), self.assertRaises(TeacherSyncError):self.resolve(source, changed)

    def test_wrong_cv_role_subject_term_page_and_profile_ref_rejected(self):
        source, review = self.fixture()
        for key, value in (("role", "Lecturer"), ("subject_code", "MM9999"), ("yearsem_value", "20252"), ("page", True), ("page", 2), ("quote", "unreviewed claim")):
            changed = deepcopy(review);changed["decisions"][0]["target_legacy_course"]["proof"]["claims"][0][key] = value
            with self.subTest(key=key), self.assertRaises(TeacherSyncError):self.resolve(source, changed)
        for change in (lambda d: d["evidence"][0].update(excerpt="EXAMPLE Rui with no own CV link"),
                       lambda d: d["target_legacy_course"].update(corroborating_identifiers={})):
            changed = deepcopy(review);change(changed["decisions"][0])
            with self.assertRaises(TeacherSyncError):self.resolve(source, changed)
        changed = deepcopy(review);changed["decisions"][0]["target_legacy_course"]["proof"]["cv_evidence"]["body_sha256"] = "0" * 64
        with self.assertRaises(TeacherSyncError):self.resolve(source, changed)

    def test_placeholders_organizations_and_ordinary_selectors_cannot_enable_mode(self):
        source, review = self.fixture()
        for name in ("N/A", "N A", "Unknown Person", "GROUP[1]", "INDUSTRIAL CENTRE", "Department Staff", "{'DEMO': 'Rui'}"):
            changed = deepcopy(review);changed["decisions"][0]["target_legacy_course"]["name"] = name
            with self.subTest(name=name), self.assertRaises(TeacherSyncError):self.resolve(source, changed)
        for key in ("target_identifiers", "target_binding_refs", "target_legacy_seed"):
            changed = deepcopy(review);changed["decisions"][0][key] = {}
            with self.subTest(key=key), self.assertRaises(TeacherSyncError):self.resolve(source, changed)

    def test_duplicate_or_changed_catalogue_is_not_disambiguated_by_name(self):
        source, review = self.fixture()
        with self.assertRaisesRegex(TeacherSyncError, "not unique"):
            self.resolve(source, review, teachers={"one": self.course_target, "two": deepcopy(self.course_target)})
        self.course_target.office = "Administrator update"
        with self.assertRaisesRegex(TeacherSyncError, "changed"):
            self.resolve(source, review)

    def test_empty_corroborating_owner_and_cross_binding_cannot_be_overridden(self):
        source, review = self.fixture()
        with self.assertRaisesRegex(TeacherSyncError, "another existing owner"):
            self.resolve(source, review, owners={("email", "rui.new@connect.polyu.hk"): {"other"}})
        record = source.records[0]
        binding = SimpleNamespace(relation_key=record.relation_key, context_digest=record.context_digest, teacher_id="other")
        with self.assertRaisesRegex(TeacherSyncError, "another teacher"):
            self.resolve(source, review, bindings=[binding])

    def test_external_id_url_alias_and_derivation_review_mismatch_rejected(self):
        source, review = self.fixture()
        for kind, value in (("orcid", "https://orcid.org/0000-0001-2345-6789"), ("scopus", "https://www.scopus.com/authid/detail.uri?authorId=123"),
                            ("researcherid", "https://www.webofscience.com/wos/author/record/A-1234-2020")):
            changed = deepcopy(review);changed["decisions"][0]["target_legacy_course"]["corroborating_identifiers"] = {kind: value}
            with self.subTest(kind=kind), self.assertRaises(TeacherSyncError):self.resolve(source, changed)
        changed = deepcopy(review);changed["decisions"][0]["target_legacy_course"]["proof"]["derivation_review"]["body_sha256"] = "0" * 64
        with self.assertRaises(TeacherSyncError):self.resolve(source, changed)

    def test_personal_profile_owner_cannot_hide_in_another_context_or_url_alias(self):
        corroborating = "https://www.polyu.edu.hk/mm/people/research-students/another-owned-page"
        source, review = self.fixture(corroborating={"email": "rui.new@connect.polyu.hk", "profile_url": corroborating})
        for profile in (source.records[0].fields["profile_url"], corroborating):
            for suffix in ("", "/", "#contact"):
                binding = SimpleNamespace(relation_key=profile + suffix, context_digest="0" * 64, teacher_id="other")
                with self.subTest(profile=profile, suffix=suffix), self.assertRaisesRegex(TeacherSyncError, "personal profile binding"):
                    self.resolve(source, review, bindings=[binding])

    def test_own_contexts_and_shared_roster_references_do_not_change_owner_state(self):
        for reference in ("https://www.polyu.edu.hk/mm/people/research-students",
                          "https://example.edu/people/research-students/rui-example"):
            source, review = self.fixture(corroborating={"email": "rui.new@connect.polyu.hk", "profile_url": reference})
            target, state = self.resolve(source, review)
            bindings = [SimpleNamespace(relation_key=source.records[0].relation_key, context_digest="0" * 64, teacher_id=target),
                        SimpleNamespace(relation_key=reference, context_digest="1" * 64, teacher_id="other")]
            self.assertEqual(self.resolve(source, review, bindings=bindings), (target, state))


    def test_invalid_raw_term_is_rejected_before_historical_timezone_fallback(self):
        from teachers.services.teacher_legacy_course import _parsed_raw
        source, review = self.fixture()
        raw = deepcopy(next(iter(self.course_records(review).values()))["raw"])
        parser = importlib.import_module("courses.migrations.0002_import_courses_from_database")
        for invalid in ("", "2025", "202512", "20259", "00001", "09991", "99992", "99993", 20251, None):
            raw["yearsem_value"] = invalid
            with self.subTest(term=invalid), mock.patch.object(parser, "_parse_year_sem", side_effect=AssertionError("fallback reached")), self.assertRaises(TeacherSyncError):
                _parsed_raw(raw, parser)

    def test_malformed_staff_types_cannot_be_coerced_or_silently_skipped(self):
        from teachers.services.teacher_legacy_course import _parsed_raw
        source, review = self.fixture()
        raw = deepcopy(next(iter(self.course_records(review).values()))["raw"])
        parser = importlib.import_module("courses.migrations.0002_import_courses_from_database")
        cases = [{"teaching_staff": {"DEMO": "Rui"}}, {"teaching_staff": 7},
                 {"teaching_staff_all": [{"DEMO": "Rui"}]}, {"teaching_staff_all": "DEMO Rui"},
                 {"teaching_staff_classes": {}}, {"teaching_staff_groups": ["DEMO Rui"]},
                 {"teaching_staff_classes": [{"main_type": {}, "staff": ["DEMO Rui"]}]},
                 {"teaching_staff_classes": [{"main_staff": [None]}]},
                 {"teaching_staff_groups": [{"staff": {"DEMO": "Rui"}}]}]
        for details in cases:
            raw["details"] = details
            with self.subTest(details=details), mock.patch.object(parser, "_extract_teacher_name_sets", side_effect=AssertionError("invalid input reached old helper")), self.assertRaises(TeacherSyncError):
                _parsed_raw(raw, parser)
        # Empty/missing optional containers keep the historical text fallback.
        raw["details"] = {"teaching_staff_classes": [], "teaching_staff_groups": None, "teaching_staff_all": [], "teaching_staff": "DEMO Rui"}
        for term in ("10001", "99991", "20242", "20243"):
            raw["yearsem_value"] = term
            self.assertEqual(_parsed_raw(raw, parser), [["DEMO Rui"]])

    def test_published_corroborating_owner_conflict_is_not_cleared_by_review(self):
        source, review = self.fixture(extra_rows=[{"name": "Different Person", "email": "rui.new@connect.polyu.hk"}])
        with self.assertRaisesRegex(TeacherSyncError, "conflicting published owners"):
            self.resolve(source, review)


class HistoricalCourseReviewTests(LegacyCourseFixtureMixin, SourceMixin, TestCase):
    def setUp(self):
        super().setUp();CatalogDatabaseIdentity.objects.get_or_create(singleton=1)

    def test_compile_apply_repeat_retains_all_fields_and_later_rating(self):
        source, review = self.course_fixture();compiled = self.prepare_course(source, review)
        plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertEqual(plan["payload"]["counts"]["bindings_created"], 1)
        Teacher.objects.filter(pk=self.course_target.pk).update(rating_overall=8.5, rating_reviews_count=1)
        before = list(Teacher.objects.values())
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(list(Teacher.objects.values()), before)
        self.assertEqual(CatalogSyncChange.objects.filter(model_label__iexact="teachers.teacher").count(), 0)
        for repeated in (compiled, self.prepare_course(source, review)):
            fresh = build_teacher_plan(repeated)
            self.assertTrue(all(fresh["payload"][key] == [] for key in ("changes", "bindings", "observations")))
            synchronize_teachers(repeated, reviewed_plan=fresh)
        self.assertEqual(TeacherSourceBinding.objects.count(), 1)

    def test_equivalent_old_target_can_have_another_uuid(self):
        source, review = self.course_fixture();original = self.course_target.pk
        self.course_target.delete();replacement = Teacher.objects.create(**self.course_values)
        compiled = self.prepare_course(source, review)
        self.assertNotEqual(original, replacement.pk)
        self.assertEqual(set(build_teacher_plan(compiled)["payload"]["identity_state"]), {str(replacement.pk)})
        self.assertNotIn(str(original), json.dumps(review))

    def test_portable_version_missing_hold_and_boolean_hold_rejected(self):
        source, review = self.course_fixture()
        for change in (lambda r: r.update(version=3), lambda r: r["decisions"].pop(),
                       lambda r: next(d for d in r["decisions"] if d.get("field") == "years_experience").update(before_value=False)):
            changed = deepcopy(review);change(changed)
            with self.subTest(change=change), self.assertRaises(TeacherSyncError):self.prepare_course(source, changed)

    def test_compiled_capability_downgrade_and_attachment_tamper_rejected(self):
        source, review = self.course_fixture();self.prepare_course(source, review)
        path = Path(self.directory.name) / "compiled-1/manifest.json";original = path.read_text();manifest = json.loads(original)
        self.assertIn(FEATURE, manifest["required_features"])
        manifest["required_features"].remove(FEATURE);path.write_text(json.dumps(manifest))
        with self.assertRaises(TeacherSyncError):load_teacher_source(path)
        path.write_text(original)
        (path.parent / "historical/subset.json").write_text("{}")
        with self.assertRaises(TeacherSyncError):load_teacher_source(path)

    def test_new_projection_phantom_or_empty_owner_after_preview_refused(self):
        source, review = self.course_fixture();compiled = self.prepare_course(source, review);plan = build_teacher_plan(compiled)
        duplicate = Teacher.objects.create(**self.course_values)
        with self.assertRaises(TeacherSyncError):synchronize_teachers(compiled, reviewed_plan=plan)
        duplicate.delete();other = Teacher.objects.create(name="Other Person", email="rui.new@connect.polyu.hk")
        with self.assertRaises(TeacherSyncError):synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(TeacherSourceBinding.objects.count(), 0)
        other.delete();synchronize_teachers(compiled, reviewed_plan=plan)

    def test_compilation_then_profile_drift_refused_before_writes(self):
        source, review = self.course_fixture();compiled = self.prepare_course(source, review)
        Teacher.objects.filter(pk=self.course_target.pk).update(tags=["admin"])
        with self.assertRaises(TeacherSyncError):build_teacher_plan(compiled)
        self.assertEqual(TeacherSourceBinding.objects.count(), 0)

    def test_personal_profile_binding_check_keeps_namespace_and_binding_kind_scope(self):
        source, review = self.course_fixture();record = source.records[0]
        other = Teacher.objects.create(name="Other Person")
        for namespace, kind in (("independent-source", "profile"), (source.namespace, "department")):
            TeacherSourceBinding.objects.create(namespace=namespace, binding_kind=kind, relation_key=record.relation_key,
                                                context_digest="0" * 64, teacher=other)
        compiled = self.prepare_course(source, review);plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["counts"]["bindings_created"], 1)
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(build_teacher_plan(compiled)["payload"]["bindings"], [])
        TeacherSourceBinding.objects.create(namespace=source.namespace, relation_key=record.relation_key,
                                            context_digest="0" * 64, teacher=other)
        with self.assertRaisesRegex(TeacherSyncError, "personal profile binding"):
            self.prepare_course(source, review)

    def test_new_foreign_profile_context_after_preview_refuses_apply_and_can_retry(self):
        source, review = self.course_fixture();compiled = self.prepare_course(source, review);plan = build_teacher_plan(compiled)
        other = Teacher.objects.create(name="Other Person")
        binding = TeacherSourceBinding.objects.create(namespace=source.namespace,
            relation_key=source.records[0].relation_key + "/#contact", context_digest="0" * 64, teacher=other)
        before = list(Teacher.objects.values())
        with self.assertRaisesRegex(TeacherSyncError, "personal profile binding"):
            build_teacher_plan(compiled)
        with self.assertRaisesRegex(TeacherSyncError, "personal profile binding"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(), 0)
        self.assertEqual(CatalogSyncChange.objects.count(), 0)
        self.assertEqual(TeacherSourceBinding.objects.count(), 1)
        self.assertEqual(list(Teacher.objects.values()), before)
        binding.delete();synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(TeacherSourceBinding.objects.get().teacher_id, self.course_target.pk)

    def test_own_profile_contexts_allow_repeat_but_reassignment_refuses_old_input(self):
        source, review = self.course_fixture();compiled = self.prepare_course(source, review);plan = build_teacher_plan(compiled)
        binding = TeacherSourceBinding.objects.create(namespace=source.namespace,
            relation_key=source.records[0].relation_key + "/", context_digest="0" * 64, teacher=self.course_target)
        self.assertEqual(build_teacher_plan(compiled), plan)
        synchronize_teachers(compiled, reviewed_plan=plan)
        repeat = build_teacher_plan(compiled)
        self.assertTrue(all(repeat["payload"][key] == [] for key in ("changes", "bindings", "observations")))
        synchronize_teachers(compiled, reviewed_plan=repeat)
        other = Teacher.objects.create(name="Other Person")
        TeacherSourceBinding.objects.filter(pk=binding.pk).update(teacher=other)
        before = CatalogSyncRun.objects.count(), CatalogSyncChange.objects.count()
        with self.assertRaisesRegex(TeacherSyncError, "personal profile binding"):
            synchronize_teachers(compiled, reviewed_plan=repeat)
        self.assertEqual((CatalogSyncRun.objects.count(), CatalogSyncChange.objects.count()), before)

    def test_current_graph_changes_neither_select_target_nor_enter_identity_sql(self):
        source, review = self.course_fixture();compiled = self.prepare_course(source, review);plan = build_teacher_plan(compiled)
        course = Course.objects.create(subject_code="UNRELATED1", title="Existing graph may change", term_year=2025, term_semester="fall")
        course.teachers.add(self.course_target)
        self.assertEqual(build_teacher_plan(compiled), plan)
        connection = connections["default"]
        schema_probes = set()

        def forbid_graph(execute, sql, params, many, context):
            if "FROM information_schema.columns" in sql:
                schema_probes.add(params[0])
            # A migrated catalog may inspect schema and lock the graph, but must
            # never consult current courses to resolve historical identities.
            self.assertNotRegex(sql, r'(?i)\b(?:from|join)\s+"?courses_course(?:_teachers)?\b')
            return execute(sql, params, many, context)

        with connection.execute_wrapper(forbid_graph):
            synchronize_teachers(compiled, reviewed_plan=plan)
        if connection.vendor == "postgresql":
            self.assertLessEqual({"courses_course", "courses_course_teachers"}, schema_probes)
        self.assertEqual(list(course.teachers.values_list("pk", flat=True)), [self.course_target.pk])

    def test_ledger_failure_rolls_back_then_same_plan_retries(self):
        source, review = self.course_fixture();compiled = self.prepare_course(source, review);plan = build_teacher_plan(compiled)
        from teachers.services import teacher_sync
        original = teacher_sync.record_change
        calls = []
        def fail_second(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:raise RuntimeError("injected final ledger failure")
            return original(*args, **kwargs)
        with mock.patch.object(teacher_sync, "record_change", side_effect=fail_second), self.assertRaises(RuntimeError):
            synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(TeacherSourceBinding.objects.count(), 0)
        self.assertEqual(CatalogSyncChange.objects.count(), 0)
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(TeacherSourceBinding.objects.count(), 1)

    def test_mixed_batch_ordinary_profile_change_is_not_allowed(self):
        other = Teacher.objects.create(name="Other Person", email="other@polyu.edu.hk", title="Old")
        source, review = self.course_fixture(extra_rows=[{"name": other.name, "email": other.email, "title": "New"}])
        compiled = self.prepare_course(source, review)
        with self.assertRaisesRegex(TeacherSyncError, "cannot contain any Teacher profile updates"):
            build_teacher_plan(compiled)
        other.refresh_from_db();self.assertEqual(other.title, "Old")
