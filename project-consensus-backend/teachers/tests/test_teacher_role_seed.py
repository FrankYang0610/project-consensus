"""One finite role contract; synthetic fixtures are not real-person approvals."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.db import connections
from django.test import SimpleTestCase, TestCase, TransactionTestCase

from core.models import CatalogDatabaseIdentity, CatalogSyncChange, CatalogSyncRun
from teachers.models import Teacher, TeacherSourceBinding, TeacherAppointmentEvidence
from teachers.services import teacher_legacy_seed as legacy, teacher_source, teacher_sync, teacher_sync_contracts
from teachers.services.teacher_review import compile_teacher_review, prepare_reviewed_teacher_source
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, digest, load_teacher_source
from teachers.tests.test_teacher_sync import SourceMixin
from teachers.tests import test_teacher_identity_lock as lock_tests


class RoleFixtureMixin:
    def role_fixture(self, *, persist=False, chinese=True, multiple=True, role_in_title=False, database="default"):
        root = Path(self.directory.name)
        raw = dict(name="Prof Ada Example" + (" 例雅" if chinese else ""), title="Professor",
                   grade="Chair of Computing, Example University", dept_name="Computing 計算學系", email="", photo="", profile_url="")
        if role_in_title:
            raw.update(title=raw["grade"], grade="")
        target = Teacher(**legacy.normalize_legacy_seed(raw), tags=["historical"], languages=[], years_experience=None)
        if persist:
            target.save(using=database)
        self.role_target = target
        url = "https://www.polyu.edu.hk/comp/people/advisors/?sc_lang=en"
        rows = [dict(name="Prof Ada Example", department="Computing", source_url=url, role_category="Advisors", title="Professor")]
        if chinese:
            rows.append(dict(name="Prof A Example 例雅教授", department="Faculty", role_category="Honorary",
                             source_url="https://www.polyu.edu.hk/faculty/people/honorary/", title="Different current faculty role"))
        source = self.source(rows)
        records = {("legacy.json", 0): raw}
        (root / "legacy.json").write_text(json.dumps({"teachers": [raw]}, ensure_ascii=False))
        inventory = [dict(path="legacy.json", sha256=hashlib.sha256((root / "legacy.json").read_bytes()).hexdigest(), records=1, commit="a" * 40)]
        evidence = []
        def owned(name, title, grade, desc, source_url, slot):
            fields = dict(name=name, title=title, grade=grade, desc=desc)
            excerpt = " ".join([name, *title, *grade, *desc]); i = len(evidence)
            body, receipt = f"owned-{i}.html", f"owned-{i}.json"
            (root / body).write_text(excerpt)
            body_sha = hashlib.sha256((root / body).read_bytes()).hexdigest()
            (root / receipt).write_text(json.dumps(dict(body_file=body, body_sha256=body_sha, status=200)))
            evidence.append(dict(source_url=source_url, observed_at="2026-10-30T00:00:00+00:00",
                excerpt=excerpt, excerpt_sha256=hashlib.sha256(excerpt.encode()).hexdigest(), reviewer_kind="agent_investigated",
                body_file=body, body_sha256=body_sha, receipt_file=receipt,
                receipt_sha256=hashlib.sha256((root / receipt).read_bytes()).hexdigest(),
                excerpt_kind=legacy.SUMMARY_EXCERPT_KIND, owned_scope="single_person_entry", owner_locator=slot, owned_fields=fields))
            return i
        en = owned("Prof Ada Example", [raw["title"]], [raw["grade"]] if raw["grade"] else [], [], url, "/synthetic/card[1]")
        first_indices = [en]
        if chinese:
            first_indices.append(owned("例雅", ["示例大學計算學系主任"], [], [], url.replace("=en", "=tc"), "/synthetic/card[1]"))
        selected = [source.records[0]]
        contexts = [dict(selector=legacy._source_selector(source.records[0]),
                         observation={k: source.records[0].observation[k] for k in ("department", "role_category", "source_url")},
                         owned_evidence_indices=first_indices, affiliation=None)]
        aliases = []
        if chinese and multiple:
            r = source.records[1]; selected.append(r)
            index = owned(r.name, ["Honorary Professor, Computing"], [], ["Different current faculty role"], r.observation["source_url"], "/synthetic/row[2]")
            aliases.append(dict(name="Prof A Example", evidence_index=index))
            contexts.append(dict(selector=legacy._source_selector(r), observation={k: r.observation[k] for k in ("department", "role_category", "source_url")},
                owned_evidence_indices=[index], affiliation=dict(evidence_index=index, field="title", value="Computing")))
        proof = dict(kind=legacy.ROLE_PROOF, english_name="Prof Ada Example", chinese_name="例雅" if chinese else "", chinese_suffix="",
                     english_aliases=aliases, legacy_role_fields={k: raw[k] for k in ("title", "grade")},
                     role_witnesses=[dict(institution="Example University", position="Chair of Computing", legacy_fields=["title", "grade"],
                                          evidence_index=en, evidence_fields=["title", "grade"])], source_contexts=contexts,
                     explained_source_selectors=[legacy._source_selector(r) for r in source.records],
                     identity_reason="Reviewed exact old employer/appointment and owned current person; bilingual faculty alias explicitly reviewed.")
        locator = dict(file="legacy.json", row=0, raw_digest=digest(raw), normalizer=legacy.NORMALIZER, corroborating_identifiers={}, proof=proof)
        common = dict(target_legacy_seed=locator, expected_existing_context={k: getattr(target, k) for k in ("name", "email", "department")},
                      source_selectors=[legacy._source_selector(r) for r in selected], evidence=evidence, reason="Synthetic finite continuity; retain all profile values.")
        decisions = [dict(action="identity_reuse", **deepcopy(common))]
        for field in PROFILE_FIELDS:
            decisions.append(dict(action="field_hold", field=field, before_value=getattr(target, field),
                observed_candidates=[dict(file=r.file, row=r.row, raw_digest=r.raw_digest,
                                          values=r.conflicts.get(field, [r.fields[field]] if field in r.fields else [])) for r in selected], **deepcopy(common)))
        return source, dict(version=3, source_manifest_sha256=source.manifest_sha256, historical_seed_files=inventory, decisions=decisions), records

    def resolve_role(self, source, review, records, *, teachers=None, owners=None, bindings=()):
        return legacy.resolve_legacy_seed(review["decisions"][0], records=records, source_records=source.records,
            teachers=teachers or {str(self.role_target.pk): self.role_target}, owners=owners or {}, bindings=bindings)

    def prepare_role(self, source, review, *, database="default"):
        root = Path(self.directory.name); (root / "review.json").write_text(json.dumps(review, ensure_ascii=False))
        self.prepare_count = getattr(self, "prepare_count", 0) + 1
        prepared = prepare_reviewed_teacher_source(root / "manifest.json", root / "review.json", root / f"prepared-{self.prepare_count}", database=database)
        return load_teacher_source(prepared["manifest"])


class RoleSeedPureTests(RoleFixtureMixin, SourceMixin, SimpleTestCase):
    def test_english_and_unsuffixed_chinese_exact_old_fields_and_two_contexts(self):
        for chinese, role_in_title in ((False, False), (True, False), (True, True)):
            source, review, records = self.role_fixture(chinese=chinese, role_in_title=role_in_title)
            uid, state = self.resolve_role(source, review, records)
            self.assertEqual(uid, str(self.role_target.pk)); self.assertEqual(len(state["projection"]), 21)
            self.assertEqual(state["proof_kind"], legacy.ROLE_PROOF)
            self.assertEqual(len(state["explained_source_contexts"]), 2 if chinese else 1)

    def test_old_title_grade_cannot_be_swapped_or_fabricated(self):
        source, review, records = self.role_fixture()
        for change in (lambda p: p["legacy_role_fields"].update(title=p["legacy_role_fields"]["grade"], grade=p["legacy_role_fields"]["title"]),
                       lambda p: p["legacy_role_fields"].update(grade="Invented institution"), lambda p: p.update(chinese_suffix="教授")):
            changed = deepcopy(review); change(changed["decisions"][0]["target_legacy_seed"]["proof"])
            with self.subTest(change=change), self.assertRaises(TeacherSyncError): self.resolve_role(source, changed, records)

    def test_concrete_role_cannot_be_replaced_by_generic_lecturer_or_moved_evidence(self):
        source, review, records = self.role_fixture()
        for patch in ({"institution": "Lecturer", "position": "Lecturer"}, {"institution": "Department of"},
                      {"institution": "Other University"}, {"position": "Lecturer"}, {"position": "of"}, {"legacy_fields": ["name"]}, {"evidence_fields": ["name"]}):
            changed = deepcopy(review); changed["decisions"][0]["target_legacy_seed"]["proof"]["role_witnesses"][0].update(patch)
            with self.subTest(patch=patch), self.assertRaises(TeacherSyncError): self.resolve_role(source, changed, records)

    def test_every_adopted_context_requires_its_own_evidence_and_affiliation(self):
        source, review, records = self.role_fixture()
        for change in (lambda p: p["source_contexts"][1].update(owned_evidence_indices=[0]),
                       lambda p: p["source_contexts"][1].update(affiliation=None),
                       lambda p: p["source_contexts"][1]["affiliation"].update(value="Another department"),
                       lambda p: p["source_contexts"].pop()):
            changed = deepcopy(review); change(changed["decisions"][0]["target_legacy_seed"]["proof"])
            with self.subTest(change=change), self.assertRaises(TeacherSyncError): self.resolve_role(source, changed, records)

    def test_alias_requires_complete_same_chinese_name_in_that_owned_entry(self):
        source, review, records = self.role_fixture()
        for change in (lambda d: d["target_legacy_seed"]["proof"]["english_aliases"].clear(),
                       lambda d: d["target_legacy_seed"]["proof"]["english_aliases"][0].update(name="Other Person"),
                       lambda d: d["target_legacy_seed"]["proof"]["english_aliases"][0].update(evidence_index=0),
                       lambda d: d["evidence"][2]["owned_fields"].update(name="Prof A Example 別人教授")):
            changed = deepcopy(review); change(changed["decisions"][0])
            with self.subTest(change=change), self.assertRaises(TeacherSyncError): self.resolve_role(source, changed, records)

    def test_wrong_chinese_remainder_and_arbitrary_suffix_are_not_aliases(self):
        source, review, records = self.role_fixture()
        for name in ("例教授", "例雅子", "例雅 (Professor Other Person)", "例雅 另一人"):
            changed = deepcopy(review); e = changed["decisions"][0]["evidence"][1]; e["owned_fields"]["name"] = name
            e["excerpt"] = " ".join([name, *e["owned_fields"]["title"]])
            with self.subTest(name=name), self.assertRaises(TeacherSyncError): self.resolve_role(source, changed, records)

    def test_an_alias_attested_at_faculty_cannot_replace_the_primary_owned_name(self):
        source, review, records = self.role_fixture()
        changed_record = replace(source.records[0], name="Prof A Example")
        changed_source = replace(source, records=(changed_record, source.records[1]))
        decision = review["decisions"][0]; selector = legacy._source_selector(changed_record)
        decision["source_selectors"][0] = selector
        proof = decision["target_legacy_seed"]["proof"]
        proof["source_contexts"][0]["selector"] = selector; proof["explained_source_selectors"][0] = selector
        with self.assertRaisesRegex(TeacherSyncError, "reviewed alias"):
            self.resolve_role(changed_source, review, records)

    def test_whole_page_neighbor_node_missing_receipt_and_wrong_route_refuse(self):
        source, review, records = self.role_fixture()
        for change in (lambda d: d["evidence"][0].update(owned_scope="whole_page"),
                       lambda d: d["evidence"][1].update(owner_locator="/neighbor"),
                       lambda d: d["evidence"][0].pop("receipt_sha256"),
                       lambda d: d["evidence"][0].update(source_url="https://www.polyu.edu.hk/other/")):
            changed = deepcopy(review); change(changed["decisions"][0])
            with self.subTest(change=change), self.assertRaises(TeacherSyncError): self.resolve_role(source, changed, records)

    def test_duplicate_or_unexplained_source_context_and_source_observation_drift_refuse(self):
        source, review, records = self.role_fixture()
        for key in ("source_contexts", "explained_source_selectors"):
            changed = deepcopy(review); p = changed["decisions"][0]["target_legacy_seed"]["proof"]; p[key].append(deepcopy(p[key][0]))
            with self.subTest(key=key), self.assertRaises(TeacherSyncError): self.resolve_role(source, changed, records)
        for key in ("raw_digest", "context_digest", "observation"):
            r = source.records[1]; value = {**r.observation, "title": "Changed role"} if key == "observation" else "f" * 64
            changed_source = replace(source, records=(source.records[0], replace(r, **{key: value})))
            _, state = self.resolve_role(source, review, records); compiled = deepcopy(review); compiled["decisions"][0]["legacy_seed_state"] = state
            with self.subTest(key=key), self.assertRaises(TeacherSyncError): self.resolve_role(changed_source, compiled, records)
        with self.assertRaises(TeacherSyncError): self.resolve_role(replace(source, records=source.records[:1]), review, records)

    def test_other_alias_or_chinese_candidate_is_veto_not_a_selection(self):
        source, review, records = self.role_fixture()
        for name in ("Ada Example Different Person", "A Example 別人", "Other English 例雅"):
            twin = Teacher(name=name, department="Other")
            with self.subTest(name=name), self.assertRaisesRegex(TeacherSyncError, "another current Teacher"):
                self.resolve_role(source, review, records, teachers={str(t.pk): t for t in (self.role_target, twin)})
        duplicate = {**records, ("other.json", 0): {"name": "A Example 別人"}}
        with self.assertRaisesRegex(TeacherSyncError, "historical candidate"): self.resolve_role(source, review, duplicate)

    def test_duplicate21_projection_and_changed_catalog_value_refuse(self):
        source, review, records = self.role_fixture(); twin = Teacher(**legacy.normalize_legacy_seed(records[("legacy.json", 0)]))
        with self.assertRaisesRegex(TeacherSyncError, "not unique"):
            self.resolve_role(source, review, records, teachers={str(t.pk): t for t in (self.role_target, twin)})
        self.role_target.office = "Changed"
        with self.assertRaisesRegex(TeacherSyncError, "projection"): self.resolve_role(source, review, records)

    def test_foreign_context_or_profile_owner_refuses_own_bindings_repeat_stably(self):
        source, review, records = self.role_fixture(); uid, state = self.resolve_role(source, review, records)
        for r in source.records:
            b = SimpleNamespace(relation_key=r.relation_key, context_digest=r.context_digest, teacher_id="foreign")
            with self.assertRaisesRegex(TeacherSyncError, "binding points to another"): self.resolve_role(source, review, records, bindings=[b])
            b.teacher_id = uid; self.assertEqual(self.resolve_role(source, review, records, bindings=[b])[1], state)
        changed = deepcopy(review); changed["decisions"][0]["target_legacy_seed"]["corroborating_identifiers"] = {"email": "ada@polyu.edu.hk"}
        with self.assertRaisesRegex(TeacherSyncError, "another existing owner"):
            self.resolve_role(source, changed, records, owners={("email", "ada@polyu.edu.hk"): {"foreign"}})
        changed["decisions"][0]["target_legacy_seed"]["corroborating_identifiers"] = {"profile_url": "https://www.polyu.edu.hk/comp/people/staff/ada"}
        b = SimpleNamespace(relation_key="https://www.polyu.edu.hk/comp/people/staff/ada", context_digest="other", teacher_id="foreign")
        with self.assertRaisesRegex(TeacherSyncError, "different context"): self.resolve_role(source, changed, records, bindings=[b])

    def test_frozen_state_proof_and_owned_evidence_drift_refuse(self):
        source, review, records = self.role_fixture(); _, state = self.resolve_role(source, review, records)
        for mutation in (lambda d: d["target_legacy_seed"]["proof"].update(identity_reason="A later decision"),
                         lambda d: d["evidence"][0].update(observed_at="2026-10-31T00:00:00+00:00")):
            compiled = deepcopy(review); compiled["decisions"][0]["legacy_seed_state"] = state; mutation(compiled["decisions"][0])
            with self.assertRaisesRegex(TeacherSyncError, "state changed"): self.resolve_role(source, compiled, records)

    def test_malformed_role_metadata_is_a_structured_rejection(self):
        source, review, records = self.role_fixture()
        for mutation in (lambda p: p.update(chinese_suffix={}), lambda p: p["role_witnesses"][0].update(legacy_fields=[{}]),
                         lambda p: p["source_contexts"][0]["selector"].update(row=True),
                         lambda p: p["source_contexts"][1]["affiliation"].update(field={})):
            changed = deepcopy(review); mutation(changed["decisions"][0]["target_legacy_seed"]["proof"])
            with self.subTest(mutation=mutation), self.assertRaises(TeacherSyncError): self.resolve_role(source, changed, records)

    def test_R6_historical_registration_is_teacher_only(self):
        c = teacher_sync_contracts
        self.assertIn(("teachers", 1, c.TEACHER_RELEASE_BILINGUAL_R6), c.HISTORICAL_CONTRACTS)
        for kind in ("teacher_departments", "teacher_identity_supplement"):
            self.assertNotIn((kind, 1, c.TEACHER_RELEASE_BILINGUAL_R6), c.HISTORICAL_CONTRACTS)


class RoleSeedReviewTests(RoleFixtureMixin, SourceMixin, TestCase):
    def setUp(self):
        super().setUp(); CatalogDatabaseIdentity.objects.get_or_create(singleton=1)

    def test_two_context_apply_and_both_repeats_preserve_all_teacher_values(self):
        source, review, _ = self.role_fixture(persist=True); compiled = self.prepare_role(source, review)
        plan = teacher_sync.build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["changes"], []); self.assertEqual(len(plan["payload"]["bindings"]), 2)
        Teacher.objects.filter(pk=self.role_target.pk).update(rating_reviews_count=17, rating_overall=4.4)
        before = list(Teacher.objects.values()); teacher_sync.synchronize_teachers(compiled, reviewed_plan=plan)
        for next_source in (compiled, self.prepare_role(source, review)):
            repeat = teacher_sync.build_teacher_plan(next_source)
            for key in ("changes", "bindings", "observations"): self.assertEqual(repeat["payload"][key], [])
            teacher_sync.synchronize_teachers(next_source, reviewed_plan=repeat)
        self.assertEqual(list(Teacher.objects.values()), before)
        self.assertEqual(TeacherSourceBinding.objects.count(), 2); self.assertEqual(TeacherAppointmentEvidence.objects.count(), 2)
        self.assertEqual(CatalogSyncChange.objects.count(), 4)

    def test_missing_or_unknown_role_feature_refuses_actual_compiled_input(self):
        source, review, _ = self.role_fixture(persist=True); self.prepare_role(source, review)
        p = Path(self.directory.name) / "prepared-1/manifest.json"; original = json.loads(p.read_text())
        self.assertIn(legacy.ROLE_FEATURE, original["required_features"])
        with mock.patch.object(teacher_source, "REVIEW_FEATURES", teacher_source.REVIEW_FEATURES - {legacy.ROLE_FEATURE}):
            with self.assertRaisesRegex(TeacherSyncError, "supported review features"): load_teacher_source(p)
        changed = deepcopy(original); changed["required_features"].remove(legacy.ROLE_FEATURE); p.write_text(json.dumps(changed))
        with self.assertRaisesRegex(TeacherSyncError, "supported review features"): load_teacher_source(p)

    def test_all22_holds_are_required_and_types_or_profile_edits_cannot_change(self):
        source, review, records = self.role_fixture(persist=True)
        for mutation in (lambda r: r["decisions"].pop(),
                         lambda r: next(d for d in r["decisions"] if d.get("field") == "years_experience").update(before_value=False),
                         lambda r: next(d for d in r["decisions"] if d.get("field") == "languages").update(before_value=""),
                         lambda r: next(d for d in r["decisions"] if d.get("field") == "phone").update(action="field_choice", value="new")):
            changed = deepcopy(review); mutation(changed)
            with self.subTest(mutation=mutation), self.assertRaises(TeacherSyncError): compile_teacher_review(source, changed, historical_seed_records=records)
        self.assertEqual(CatalogSyncRun.objects.count(), 0)

    def test_preview_then_new_alias_candidate_or_profile_change_refuses(self):
        source, review, _ = self.role_fixture(persist=True); compiled = self.prepare_role(source, review); plan = teacher_sync.build_teacher_plan(compiled)
        outsider = Teacher.objects.create(name="A Example Another Person")
        with self.assertRaisesRegex(TeacherSyncError, "another current Teacher"): teacher_sync.synchronize_teachers(compiled, reviewed_plan=plan)
        outsider.delete(); Teacher.objects.filter(pk=self.role_target.pk).update(office="Administrator edit")
        with self.assertRaisesRegex(TeacherSyncError, "projection"): teacher_sync.synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(), 0); self.assertEqual(TeacherSourceBinding.objects.count(), 0)

    def test_second_context_foreign_binding_refuses_before_any_run(self):
        source, review, _ = self.role_fixture(persist=True); compiled = self.prepare_role(source, review); plan = teacher_sync.build_teacher_plan(compiled)
        other = Teacher.objects.create(name="Other person"); r = source.records[1]
        TeacherSourceBinding.objects.create(namespace=source.namespace, binding_kind="profile", relation_key=r.relation_key, context_digest=r.context_digest, teacher=other, evidence={})
        with self.assertRaisesRegex(TeacherSyncError, "binding points to another"): teacher_sync.synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(), 0); self.assertEqual(TeacherAppointmentEvidence.objects.count(), 0)

    def test_last_of_four_real_writes_rolls_back_and_safely_retries(self):
        source, review, _ = self.role_fixture(persist=True); compiled = self.prepare_role(source, review); plan = teacher_sync.build_teacher_plan(compiled)
        original = teacher_sync.record_change; calls = []
        def fail(*args, **kwargs):
            result = original(*args, **kwargs); calls.append(args)
            if len(calls) == 4: raise RuntimeError("synthetic fourth ledger failure")
            return result
        with mock.patch.object(teacher_sync, "record_change", side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, "fourth ledger"): teacher_sync.synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(len(calls), 4); self.assertEqual(CatalogSyncRun.objects.count(), 0)
        self.assertEqual(TeacherSourceBinding.objects.count(), 0); self.assertEqual(TeacherAppointmentEvidence.objects.count(), 0)
        teacher_sync.synchronize_teachers(compiled, reviewed_plan=plan); self.assertEqual(CatalogSyncChange.objects.count(), 4)


class RoleSeedLockTests(RoleFixtureMixin, SourceMixin, TransactionTestCase):
    persist_evidence = lock_tests.TeacherIdentityLockTests.persist_evidence
    connection_state = lock_tests.TeacherIdentityLockTests.connection_state
    locks = lock_tests.TeacherIdentityLockTests.locks
    wait_for_blocked = lock_tests.TeacherIdentityLockTests.wait_for_blocked
    exercise_late_writer = lock_tests.TeacherIdentityLockTests.exercise_late_writer

    def setUp(self):
        super().setUp()
        if connections["default"].vendor != "postgresql": self.skipTest("Requires real PostgreSQL independent connections")
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Existing sentinel", email="old@example.org")
        self.outsider = Teacher.objects.create(name="Existing outsider")
        self.evidence = dict(test=self.id(), connections=[], locks=[], events=[]); self.addCleanup(self.persist_evidence)

    def test_new_Chinese_alias_candidate_cannot_cross_fresh_locked_read(self):
        source, review, _ = self.role_fixture(persist=True); compiled = self.prepare_role(source, review)
        self.exercise_late_writer("role-alias-phantom", lambda _: Teacher.objects.create(name="A Example 不同人"), source=compiled)
        with self.assertRaisesRegex(TeacherSyncError, "another current Teacher"): teacher_sync.build_teacher_plan(compiled)

    def test_guard_only_secondary_context_owner_cannot_cross_fresh_locked_read(self):
        source, review, _ = self.role_fixture(persist=True, multiple=False); compiled = self.prepare_role(source, review); r = source.records[1]
        self.exercise_late_writer("role-faculty-owner", lambda _: TeacherSourceBinding.objects.create(namespace=source.namespace, binding_kind="profile",
            relation_key=r.relation_key, context_digest=r.context_digest, teacher=self.outsider, evidence={}), source=compiled)
        with self.assertRaisesRegex(TeacherSyncError, "binding points to another"): teacher_sync.build_teacher_plan(compiled)
