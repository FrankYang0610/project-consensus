"""Finite reviewed bilingual context; synthetic evidence is never live web truth."""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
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


class BilingualFixtureMixin:
    def bilingual_fixture(self, *, persist=True, database="default"):
        root = Path(self.directory.name)
        raw = dict(name="Prof Ada Example 例雅教授", title="Professor", grade="Computing Department, Example University",
                   dept_name="Computing 計算學系", email="", photo="", profile_url="")
        target = Teacher(**legacy.normalize_legacy_seed(raw), tags=["historical"], languages=[], years_experience=None)
        if persist: target.save(using=database)
        self.bilingual_target = target
        url = "https://www.polyu.edu.hk/comp/people/advisors/?sc_lang=en"
        source = self.source([
            dict(name="Prof Ada Example", department="Computing", source_url=url, role_category="Advisors", title="Professor", grade=""),
            dict(name="Prof ADA EXAMPLE 例雅 (COMP)", department="Faculty", role_category="Department Advisors",
                 source_url="https://www.polyu.edu.hk/faculty/people/advisors/", title="Professor, Distinguished Chair"),
        ])
        records = {("legacy.json", 0): raw}
        (root/"legacy.json").write_text(json.dumps({"teachers":[raw]},ensure_ascii=False))
        inventory = [dict(path="legacy.json",sha256=hashlib.sha256((root/"legacy.json").read_bytes()).hexdigest(),records=1,commit="a"*40)]
        evidence=[]
        for language,fields in (("en",dict(name="Prof Ada Example",title=["Professor"],grade=[raw["grade"]])),
                                ("tc",dict(name="例雅教授 (Professor Ada Example)",title=["示例大學計算學系教授"],grade=[]))):
            excerpt=" ".join([fields["name"],*fields["title"],*fields["grade"]]); body=f"{language}.html"; receipt=f"{language}.json"
            (root/body).write_text(excerpt); body_sha=hashlib.sha256((root/body).read_bytes()).hexdigest()
            (root/receipt).write_text(json.dumps(dict(body_file=body,body_sha256=body_sha,status=200)))
            evidence.append(dict(source_url=url.replace("=en","="+language),observed_at="2026-10-30T00:00:00+00:00",
                excerpt=excerpt,excerpt_sha256=hashlib.sha256(excerpt.encode()).hexdigest(),reviewer_kind="agent_investigated",
                body_file=body,body_sha256=body_sha,receipt_file=receipt,receipt_sha256=hashlib.sha256((root/receipt).read_bytes()).hexdigest(),
                excerpt_kind=legacy.SUMMARY_EXCERPT_KIND,owned_scope="single_person_entry",owner_locator="/synthetic/card[1]",owned_fields=fields))
        selected=source.records[0]
        proof=dict(kind=legacy.BILINGUAL_PROOF,english_name=selected.name,chinese_name="例雅",chinese_suffix="教授",legacy_grade=raw["grade"],
            source_context={k:selected.observation[k] for k in ("department","role_category","source_url")},owned_evidence_indices=[0,1],
            explained_source_selectors=[legacy._source_selector(r) for r in source.records],identity_reason="Reviewer checked the same person and exact institution role in both owned cards; faculty context is guard-only.")
        locator=dict(file="legacy.json",row=0,raw_digest=digest(raw),normalizer=legacy.NORMALIZER,corroborating_identifiers={},proof=proof)
        common=dict(target_legacy_seed=locator,expected_existing_context={k:getattr(target,k) for k in ("name","email","department")},
            source_selectors=[legacy._source_selector(selected)],reason="Synthetic explicitly reviewed bilingual continuity, identity only.",evidence=evidence)
        decisions=[dict(action="identity_reuse",**deepcopy(common))]
        for field in PROFILE_FIELDS:
            decisions.append(dict(action="field_hold",field=field,before_value=getattr(target,field),observed_candidates=[dict(
                file=selected.file,row=selected.row,raw_digest=selected.raw_digest,values=selected.conflicts.get(field,[selected.fields[field]] if field in selected.fields else []))],**deepcopy(common)))
        return source,dict(version=3,source_manifest_sha256=source.manifest_sha256,historical_seed_files=inventory,decisions=decisions),records

    def resolve_bilingual(self, source, review, records, *, teachers=None, bindings=(), owners=None):
        return legacy.resolve_legacy_seed(review["decisions"][0],records=records,
            teachers=teachers or {str(self.bilingual_target.pk):self.bilingual_target},source_records=source.records,owners=owners or {},bindings=bindings)

    def prepare_bilingual(self, source, review, *, database="default"):
        root=Path(self.directory.name);(root/"review.json").write_text(json.dumps(review,ensure_ascii=False))
        self.prepared_count=getattr(self,"prepared_count",0)+1
        result=prepare_reviewed_teacher_source(root/"manifest.json",root/"review.json",root/f"prepared-{self.prepared_count}",database=database)
        return load_teacher_source(result["manifest"])


class BilingualSeedPureTests(BilingualFixtureMixin, SourceMixin, SimpleTestCase):
    def test_explicit_two_contexts_resolve_one_old_target_and_guard_faculty(self):
        source,review,records=self.bilingual_fixture(persist=False)
        uid,state=self.resolve_bilingual(source,review,records)
        self.assertEqual(uid,str(self.bilingual_target.pk));self.assertEqual(len(state["projection"]),21)
        self.assertEqual(len(state["explained_source_contexts"]),2)
        self.assertEqual({r["permitted_binding_owner"] for r in state["explained_source_contexts"]},{uid})
        self.assertEqual(review["decisions"][0]["source_selectors"],[legacy._source_selector(source.records[0])])

    def test_short_or_wrong_chinese_core_cannot_be_repaired_with_arbitrary_suffix(self):
        source,review,records=self.bilingual_fixture(persist=False)
        for core,suffix in (("例","雅教授"),("例","教授"),("例亞","教授"),("例雅教","授")):
            changed=deepcopy(review);changed["decisions"][0]["target_legacy_seed"]["proof"].update(chinese_name=core,chinese_suffix=suffix)
            with self.subTest(core=core),self.assertRaises(TeacherSyncError):self.resolve_bilingual(source,changed,records)

    def test_whole_page_missing_receipt_and_disagreeing_owned_card_are_rejected(self):
        source,review,records=self.bilingual_fixture(persist=False)
        mutations=[lambda d:d["evidence"][0].update(owned_scope="whole_page"),lambda d:d["evidence"][0].pop("receipt_sha256"),
                   lambda d:d["evidence"][1].update(owner_locator="/synthetic/card[2]"),lambda d:d["evidence"][0]["owned_fields"].update(grade=["Another institution"]),
                   lambda d:d["evidence"][1]["owned_fields"].update(name="另一人教授"),lambda d:d["evidence"][0].pop("owned_fields")]
        for change in mutations:
            changed=deepcopy(review);change(changed["decisions"][0])
            with self.subTest(change=change),self.assertRaises(TeacherSyncError):self.resolve_bilingual(source,changed,records)

    def test_parenthesized_English_name_cannot_contradict_same_owned_Chinese_field(self):
        source,review,records=self.bilingual_fixture(persist=False)
        item=review["decisions"][0]["evidence"][1]
        item["owned_fields"]["name"]="例雅教授 (Professor Completely Other)"
        item["excerpt"]=" ".join([item["owned_fields"]["name"],*item["owned_fields"]["title"]])
        item["excerpt_sha256"]=hashlib.sha256(item["excerpt"].encode()).hexdigest()
        with self.assertRaisesRegex(TeacherSyncError,"owned names"):
            self.resolve_bilingual(source,review,records)

    def test_missing_or_other_institution_grade_and_multiple_21_candidates_refuse(self):
        source,review,records=self.bilingual_fixture(persist=False)
        for value in ("",None,[],"Different University"):
            changed=deepcopy(records);changed[("legacy.json",0)]["grade"]=value;r=deepcopy(review)
            r["decisions"][0]["target_legacy_seed"]["raw_digest"]=digest(changed[("legacy.json",0)])
            with self.subTest(value=value),self.assertRaises(TeacherSyncError):self.resolve_bilingual(source,r,changed)
        twin=Teacher(**legacy.normalize_legacy_seed(records[("legacy.json",0)]))
        with self.assertRaisesRegex(TeacherSyncError,"not unique"):
            self.resolve_bilingual(source,review,records,teachers={str(t.pk):t for t in (self.bilingual_target,twin)})

    def test_other_full_name_candidate_is_veto_even_with_different_chinese_unit(self):
        source,review,records=self.bilingual_fixture(persist=False)
        for name in ("Ada Example 不同人 (OTHER)","Another English Name 例雅"):
            outsider=Teacher(name=name,department="Other institution")
            with self.subTest(name=name),self.assertRaisesRegex(TeacherSyncError,"another current Teacher"):
                self.resolve_bilingual(source,review,records,teachers={str(t.pk):t for t in (self.bilingual_target,outsider)})

    def test_unexplained_or_deleted_faculty_context_and_guard_drift_refuse(self):
        source,review,records=self.bilingual_fixture(persist=False)
        changed=deepcopy(review);changed["decisions"][0]["target_legacy_seed"]["proof"]["explained_source_selectors"].pop()
        with self.assertRaisesRegex(TeacherSyncError,"unexplained"):self.resolve_bilingual(source,changed,records)
        from dataclasses import replace
        _,state=self.resolve_bilingual(source,review,records);compiled=deepcopy(review);compiled["decisions"][0]["legacy_seed_state"]=state
        for changed_record in (replace(source.records[1],observation={**source.records[1].observation,"title":"Changed Chair"}),
                               replace(source.records[1],context_digest="b"*64),replace(source.records[1],raw_digest="c"*64)):
            changed_source=replace(source,records=(source.records[0],changed_record))
            with self.subTest(record=changed_record),self.assertRaises(TeacherSyncError):self.resolve_bilingual(changed_source,compiled,records)
        with self.assertRaises(TeacherSyncError):self.resolve_bilingual(replace(source,records=source.records[:1]),review,records)

    def test_foreign_faculty_binding_refuses_but_own_bindings_do_not_drift(self):
        from types import SimpleNamespace
        source,review,records=self.bilingual_fixture(persist=False);uid,state=self.resolve_bilingual(source,review,records)
        for record in source.records:
            binding=SimpleNamespace(relation_key=record.relation_key,context_digest=record.context_digest,teacher_id="another-uuid")
            with self.assertRaisesRegex(TeacherSyncError,"binding points to another"):self.resolve_bilingual(source,review,records,bindings=[binding])
            binding.teacher_id=uid;self.assertEqual(self.resolve_bilingual(source,review,records,bindings=[binding])[1],state)

    def test_proof_kind_cannot_masquerade_as_resource_and_R5_contract_is_teacher_only(self):
        source,review,records=self.bilingual_fixture(persist=False);review["decisions"][0]["target_legacy_seed"]["proof"]["kind"]="reviewed_official_resource_continuity_v1"
        with self.assertRaises(TeacherSyncError):self.resolve_bilingual(source,review,records)
        c=teacher_sync_contracts
        self.assertIn(("teachers",1,c.TEACHER_RELEASE_R5),c.HISTORICAL_CONTRACTS)
        self.assertNotIn(("teacher_departments",1,c.TEACHER_RELEASE_R5),c.HISTORICAL_CONTRACTS)
        self.assertNotIn(("teacher_identity_supplement",1,c.TEACHER_RELEASE_R5),c.HISTORICAL_CONTRACTS)


class BilingualSeedReviewTests(BilingualFixtureMixin, SourceMixin, TestCase):
    def setUp(self):
        super().setUp();CatalogDatabaseIdentity.objects.get_or_create(singleton=1)

    def test_apply_binds_CHC_only_retains_all34_and_same_and_fresh_repeat(self):
        source,review,_=self.bilingual_fixture();compiled=self.prepare_bilingual(source,review)
        plan=teacher_sync.build_teacher_plan(compiled);self.assertEqual(plan["payload"]["changes"],[])
        self.assertEqual(len(plan["payload"]["bindings"]),1);self.assertEqual(len(plan["payload"]["observations"]),1)
        Teacher.objects.filter(pk=self.bilingual_target.pk).update(rating_reviews_count=11,rating_overall=4.2)
        before=list(Teacher.objects.values());teacher_sync.synchronize_teachers(compiled,reviewed_plan=plan)
        for again in (compiled,self.prepare_bilingual(source,review)):
            repeated=teacher_sync.build_teacher_plan(again)
            for k in ("changes","bindings","observations"):self.assertEqual(repeated["payload"][k],[])
            teacher_sync.synchronize_teachers(again,reviewed_plan=repeated)
        self.assertEqual(list(Teacher.objects.values()),before);self.assertEqual(TeacherSourceBinding.objects.count(),1)
        self.assertEqual(TeacherAppointmentEvidence.objects.count(),1)
        self.assertEqual(CatalogSyncChange.objects.filter(model_label="teachers.teacher").count(),0)
        self.assertFalse(TeacherSourceBinding.objects.filter(relation_key=source.records[1].relation_key).exists())

    def test_feature_is_required_and_unrecognized_capability_rejects_actual_compiled_manifest(self):
        source,review,_=self.bilingual_fixture();self.prepare_bilingual(source,review)
        p=Path(self.directory.name)/"prepared-1/manifest.json";original=json.loads(p.read_bytes())
        self.assertIn(legacy.BILINGUAL_FEATURE,original["required_features"])
        with mock.patch.object(teacher_source,"REVIEW_FEATURES",teacher_source.REVIEW_FEATURES-{legacy.BILINGUAL_FEATURE}):
            with self.assertRaisesRegex(TeacherSyncError,"supported review features"):load_teacher_source(p)
        changed=deepcopy(original);changed["required_features"].remove(legacy.BILINGUAL_FEATURE);p.write_text(json.dumps(changed))
        with self.assertRaisesRegex(TeacherSyncError,"supported review features"):load_teacher_source(p)

    def test_missing_hold_or_null_list_boolean_typed_changes_refuse(self):
        source,review,records=self.bilingual_fixture()
        mutations=[lambda r:r["decisions"].pop(),lambda r:next(d for d in r["decisions"] if d.get("field")=="years_experience").update(before_value=False),
                   lambda r:next(d for d in r["decisions"] if d.get("field")=="languages").update(before_value=""),
                   lambda r:next(d for d in r["decisions"] if d.get("field")=="phone").update(action="field_choice",value="new")]
        for change in mutations:
            changed=deepcopy(review);change(changed)
            with self.subTest(change=change),self.assertRaises(TeacherSyncError):compile_teacher_review(source,changed,historical_seed_records=records)
        self.assertEqual(CatalogSyncRun.objects.count(),0)

    def test_preview_then_foreign_guard_binding_refuses_atomically_and_retries(self):
        source,review,_=self.bilingual_fixture();compiled=self.prepare_bilingual(source,review);plan=teacher_sync.build_teacher_plan(compiled)
        other=Teacher.objects.create(name="Outside Person");record=source.records[1]
        bad=TeacherSourceBinding.objects.create(namespace=source.namespace,binding_kind="profile",relation_key=record.relation_key,context_digest=record.context_digest,teacher=other,evidence={})
        with self.assertRaisesRegex(TeacherSyncError,"binding points to another"):teacher_sync.synchronize_teachers(compiled,reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(),0);self.assertEqual(TeacherAppointmentEvidence.objects.count(),0)
        bad.delete();teacher_sync.synchronize_teachers(compiled,reviewed_plan=plan);self.assertEqual(TeacherSourceBinding.objects.count(),1)

    def test_preview_then_new_same_English_candidate_refuses_despite_unique21(self):
        source,review,_=self.bilingual_fixture();compiled=self.prepare_bilingual(source,review);plan=teacher_sync.build_teacher_plan(compiled)
        Teacher.objects.create(name="Prof Ada Example 不同人 (OTHER)",department="Another institution")
        with self.assertRaisesRegex(TeacherSyncError,"another current Teacher"):teacher_sync.synchronize_teachers(compiled,reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(),0);self.assertEqual(TeacherSourceBinding.objects.count(),0)

    def test_second_record_write_failure_rolls_back_and_can_retry(self):
        source,review,_=self.bilingual_fixture();compiled=self.prepare_bilingual(source,review);plan=teacher_sync.build_teacher_plan(compiled)
        original=teacher_sync.record_change;calls=[]
        def fail(*args,**kwargs):
            calls.append(args)
            if len(calls)==2:raise RuntimeError("synthetic second ledger failure")
            return original(*args,**kwargs)
        with mock.patch.object(teacher_sync,"record_change",side_effect=fail):
            with self.assertRaisesRegex(RuntimeError,"second ledger"):teacher_sync.synchronize_teachers(compiled,reviewed_plan=plan)
        self.assertEqual(TeacherSourceBinding.objects.count(),0);self.assertEqual(TeacherAppointmentEvidence.objects.count(),0)
        self.assertEqual(CatalogSyncRun.objects.count(),0);teacher_sync.synchronize_teachers(compiled,reviewed_plan=plan)
        self.assertEqual(TeacherSourceBinding.objects.count(),1)


class BilingualSeedLockTests(BilingualFixtureMixin, SourceMixin, TransactionTestCase):
    persist_evidence=lock_tests.TeacherIdentityLockTests.persist_evidence
    connection_state=lock_tests.TeacherIdentityLockTests.connection_state
    locks=lock_tests.TeacherIdentityLockTests.locks
    wait_for_blocked=lock_tests.TeacherIdentityLockTests.wait_for_blocked
    exercise_late_writer=lock_tests.TeacherIdentityLockTests.exercise_late_writer

    def setUp(self):
        super().setUp()
        if connections["default"].vendor!="postgresql":self.skipTest("Requires real PostgreSQL independent connections")
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher=Teacher.objects.create(name="Existing sentinel",email="old@example.org")
        self.outsider=Teacher.objects.create(name="Existing outsider")
        self.evidence=dict(test=self.id(),connections=[],locks=[],events=[]);self.addCleanup(self.persist_evidence)

    def test_new_name_candidate_cannot_cross_locked_fresh_read(self):
        source,review,_=self.bilingual_fixture();compiled=self.prepare_bilingual(source,review)
        self.exercise_late_writer("bilingual-name-phantom",lambda _:Teacher.objects.create(name="Ada Example 另一人 (OTHER)"),source=compiled)
        with self.assertRaisesRegex(TeacherSyncError,"another current Teacher"):teacher_sync.build_teacher_plan(compiled)

    def test_guard_only_faculty_binding_cannot_cross_locked_fresh_read(self):
        source,review,_=self.bilingual_fixture();compiled=self.prepare_bilingual(source,review);r=source.records[1]
        self.exercise_late_writer("bilingual-faculty-binding",lambda _:TeacherSourceBinding.objects.create(namespace=source.namespace,binding_kind="profile",
            relation_key=r.relation_key,context_digest=r.context_digest,teacher=self.outsider,evidence={}),source=compiled)
        with self.assertRaisesRegex(TeacherSyncError,"binding points to another"):teacher_sync.build_teacher_plan(compiled)
