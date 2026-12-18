"""Reviewed person identity does not certify inherited course/term claims."""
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
from courses.models import Course
from teachers.models import Teacher, TeacherSourceBinding
from teachers.services.teacher_legacy_course import CATALOG_FIELDS, IDENTITY_FEATURE, IDENTITY_PROOF, resolve_legacy_course
from teachers.services.teacher_legacy_seed import SUMMARY_EXCERPT_KIND, _source_selector, _role_owned_entry
from teachers.services.teacher_department_evidence import (PDF_SUMMARY_EXCERPT_KIND, DepartmentEvidenceError, collect_body_evidence_inputs, collect_receipt_evidence_inputs)
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, load_teacher_source, teacher_review_features
from teachers.services.teacher_sync import build_teacher_plan, synchronize_teachers
from teachers.tests.test_teacher_legacy_course import LegacyCourseFixtureMixin
from teachers.tests.test_teacher_sync import SourceMixin
from teachers.tests import test_teacher_identity_lock as lock_tests


class CourseIdentityFixtureMixin(LegacyCourseFixtureMixin):
    def identity_fixture(self, *, persist=False, multiple=True, alias=True, chinese=False, extra_rows=(), database="default"):
        values = {field: "" for field in CATALOG_FIELDS}
        values.update(name="EXAMPLE Rui", department="OLD COURSE OFFERING UNIT", tags=[], languages=[], years_experience=None)
        target = Teacher(**values) if persist else SimpleNamespace(id="synthetic-identity-target", **values)
        if persist:
            target.save(using=database)
        _, original = self.course_fixture(target=target, database=database)
        # Keep the original parser/receipt fixture, changing its old unit and raw
        # digest consistently rather than faking a modern identity locator.
        target.department = self.course_values["department"]
        if persist:
            target.save(using=database, update_fields=["department"])
        self.course_values["department"] = target.department
        rows = [dict(name="Robin EXAMPLE" if alias else "EXAMPLE Rui", department="Current Language Centre",
                     source_url="https://www.polyu.edu.hk/elc/people/advisors/", role_category="advisors", title="Current lecturer")]
        if multiple:
            rows.append(dict(name="EXAMPLE Rui" + (" 例睿教授" if chinese else ""), department="Faculty of Humanities", role_category="adjunct",
                             source_url="https://www.polyu.edu.hk/fh/people/adjunct/", title="Separate affiliation"))
        source = self.source([*rows, *extra_rows])
        root, evidence = Path(self.directory.name), []

        def owned(name, title, desc, url, slot):
            fields = dict(name=name, title=title, grade=[], desc=desc)
            excerpt = " ".join([name, *title, *desc]); i = len(evidence)
            body, receipt = f"identity-owned-{i}.html", f"identity-owned-{i}.receipt.json"
            (root / body).write_text(excerpt)
            body_sha = hashlib.sha256((root / body).read_bytes()).hexdigest()
            (root / receipt).write_text(json.dumps(dict(body_file=body, body_sha256=body_sha, status=200)))
            evidence.append(dict(source_url=url, observed_at="2026-10-30T00:00:00+00:00", excerpt=excerpt,
                excerpt_sha256=hashlib.sha256(excerpt.encode()).hexdigest(), reviewer_kind="agent_investigated",
                body_file=body, body_sha256=body_sha, receipt_file=receipt,
                receipt_sha256=hashlib.sha256((root / receipt).read_bytes()).hexdigest(),
                excerpt_kind=SUMMARY_EXCERPT_KIND, owned_scope="single_person_entry", owner_locator=slot, owned_fields=fields))
            return i

        quote = "My full name is EXAMPLE Rui. I also use Robin EXAMPLE."
        anchor = owned("EXAMPLE Rui", ["Director, Example Language Centre"], [quote, "rui.owned@polyu.edu.hk"],
                       "https://www.polyu.edu.hk/elc/people/staff/rui-example/", "/synthetic/biography[1]")
        selected, contexts = source.records[:len(rows)], []
        for record in selected:
            i = owned(record.name, [record.fields["title"]], [], record.observation["source_url"], "/synthetic/person[1]")
            contexts.append(dict(selector=_source_selector(record),
                observation={k: record.observation[k] for k in ("department", "role_category", "source_url")}, owned_evidence_indices=[i]))
        locator = deepcopy(original["decisions"][0]["target_legacy_course"])
        locator["selectors"] = locator["selectors"][:1]
        locator["corroborating_identifiers"] = {}
        locator["proof"] = dict(kind=IDENTITY_PROOF, historical_teaching="retained_unverified",
            identity_reason="Synthetic owned person continuity; neither old offering unit nor an old term is asserted as employment or teaching evidence.",
            derivation_review=original["decisions"][0]["target_legacy_course"]["proof"]["derivation_review"], chinese_name="例睿" if chinese else "",
            identity_anchor=dict(evidence_index=anchor, institution="Example Language Centre", position="Director", role_fields=["title"]),
            english_aliases=[dict(name="Robin EXAMPLE", evidence_index=anchor, field="desc", quote=quote,
                reason="The same first-person entry expressly gives both names.")] if alias else [], source_contexts=contexts,
            explained_source_selectors=[_source_selector(r) for r in selected])
        common = dict(target_legacy_course=locator, expected_existing_context={k: getattr(target, k) for k in ("name", "email", "department")},
            source_selectors=[_source_selector(r) for r in selected], evidence=evidence, reason="Reviewed identity only; preserve all profile fields and inherited relationships.")
        decisions = [dict(action="identity_reuse", **deepcopy(common))]
        for field in PROFILE_FIELDS:
            decisions.append(dict(action="field_hold", field=field, before_value=getattr(target, field),
                observed_candidates=[dict(file=r.file, row=r.row, raw_digest=r.raw_digest,
                    values=r.conflicts.get(field, [r.fields[field]] if field in r.fields else [])) for r in selected], **deepcopy(common)))
        return source, dict(version=4, source_manifest_sha256=source.manifest_sha256,
            historical_course_files=original["historical_course_files"], decisions=decisions)

    def pdf_identity_fixture(self, **kwargs):
        source, review = self.identity_fixture(**kwargs)
        root = Path(self.directory.name)
        entries = deepcopy(review["decisions"][0]["evidence"])
        personal = deepcopy(entries[0]); person_index = len(entries)
        pdf_url = "https://www.polyu.edu.hk/elc/files/own-history.pdf?rev=one&hash=two"
        personal["owned_links"] = [pdf_url]
        body = root / personal["body_file"]
        body.write_text('<html><section><h1>EXAMPLE Rui</h1><a href="'+pdf_url.replace('&', '&amp;')+'">Own CV</a></section></html>')
        personal["body_sha256"] = hashlib.sha256(body.read_bytes()).hexdigest()
        receipt = root / personal["receipt_file"]
        receipt.write_text(json.dumps(dict(body_file=personal["body_file"], body_sha256=personal["body_sha256"], status=200)))
        personal["receipt_sha256"] = hashlib.sha256(receipt.read_bytes()).hexdigest()
        entries.append(personal)
        pdf = entries[0]; pdf.update(source_url=pdf_url, excerpt_kind=PDF_SUMMARY_EXCERPT_KIND,
            owned_scope="single_person_document", pdf_pages=[1,3], personal_page_evidence_index=person_index,
            owner_locator="Reviewed pages 1 and 3, named person's CV", body_file="own-history.pdf", receipt_file="own-history.coupling.json")
        (root/pdf["body_file"]).write_bytes(b"%PDF-1.7\nSynthetic identity fixture; not a real biography.\n%%EOF")
        pdf["body_sha256"] = hashlib.sha256((root/pdf["body_file"]).read_bytes()).hexdigest()
        native = root/"own-history.native.json"
        native.write_text(json.dumps(dict(status=200, request_url=pdf_url, final_url=pdf_url, body_sha256=pdf["body_sha256"])))
        pdf["native_acquisition_receipt"] = dict(body_file=native.name, body_sha256=hashlib.sha256(native.read_bytes()).hexdigest())
        coupling = root/pdf["receipt_file"]
        coupling.write_text(json.dumps(dict(body_file=pdf["body_file"], body_sha256=pdf["body_sha256"], http_status=200)))
        pdf["receipt_sha256"] = hashlib.sha256(coupling.read_bytes()).hexdigest()
        for decision in review["decisions"]:
            decision["evidence"] = deepcopy(entries)
        return source, review

    def verify_pdf_archive(self, review):
        root = Path(self.directory.name)
        inputs, _ = collect_body_evidence_inputs(review["decisions"], root)
        return collect_receipt_evidence_inputs(review["decisions"], root, body_inputs=inputs)

    def resolve_identity(self, source, review, *, teachers=None, owners=None, bindings=()):
        return resolve_legacy_course(review["decisions"][0], records=self.course_records(review), source_records=source.records,
            teachers=teachers or {str(self.course_target.id): self.course_target}, owners=owners or {}, bindings=bindings)


class CourseIdentityPureTests(CourseIdentityFixtureMixin, SourceMixin, SimpleTestCase):
    def test_reviewed_pdf_uses_real_body_native_receipt_and_own_personal_link(self):
        source, review = self.pdf_identity_fixture()
        self.verify_pdf_archive(review)
        uid, state = self.resolve_identity(source, review)
        self.assertEqual(uid, str(self.course_target.id))
        self.assertEqual(state["historical_teaching"], "retained_unverified")

    def test_pdf_page_person_and_link_metadata_are_exact_not_boolean(self):
        source, review = self.pdf_identity_fixture()
        for patch in ({"pdf_pages": []}, {"pdf_pages": [True]}, {"pdf_pages": [0]}, {"pdf_pages": [3,1]},
                      {"personal_page_evidence_index": True}, {"personal_page_evidence_index": 0},
                      {"owned_scope": "single_person_entry"}, {"source_url": "https://other.example/own.pdf"}):
            changed = deepcopy(review); changed["decisions"][0]["evidence"][0].update(patch)
            with self.subTest(patch=patch), self.assertRaises(TeacherSyncError):
                self.resolve_identity(source, changed)
        changed = deepcopy(review); changed["decisions"][0]["evidence"][-1]["owned_links"] = []
        with self.assertRaisesRegex(TeacherSyncError, "explicit reviewed link"):
            self.resolve_identity(source, changed)
        changed = deepcopy(review); person = changed["decisions"][0]["evidence"][-1]
        person["owned_fields"]["name"] = "Other Person"
        person["excerpt"] = " ".join([person["owned_fields"]["name"], *person["owned_fields"]["title"], *person["owned_fields"]["desc"]])
        with self.assertRaisesRegex(TeacherSyncError, "do not name"):
            self.resolve_identity(source, changed)

    def test_pdf_archive_refuses_resigned_wrong_body_link_or_native_receipt(self):
        for mode in ("html_as_pdf", "pdf_as_html", "missing_link", "native_wrong_body", "native_non200", "native_query_reordered", "missing_native", "coupling_wrong_body"):
            source, review = self.pdf_identity_fixture(); root = Path(self.directory.name)
            entries = review["decisions"][0]["evidence"]; pdf, page = entries[0], entries[-1]
            if mode in {"html_as_pdf", "pdf_as_html", "missing_link"}:
                target = pdf if mode == "html_as_pdf" else page
                data = b"<html>not pdf</html>" if mode == "html_as_pdf" else b"%PDF-1.7" if mode == "pdf_as_html" else b"<html>no PDF link</html>"
                (root/target["body_file"]).write_bytes(data); target["body_sha256"] = hashlib.sha256(data).hexdigest()
            elif mode == "missing_native":
                pdf.pop("native_acquisition_receipt")
            elif mode == "coupling_wrong_body":
                path = root/pdf["receipt_file"]; data=json.loads(path.read_text());data["body_sha256"]="0"*64;path.write_text(json.dumps(data));pdf["receipt_sha256"]=hashlib.sha256(path.read_bytes()).hexdigest()
            else:
                native=pdf["native_acquisition_receipt"];path=root/native["body_file"];data=json.loads(path.read_text())
                if mode == "native_wrong_body": data["body_sha256"]="0"*64
                elif mode == "native_non200": data["status"]=404
                else: data["final_url"]=data["final_url"].replace("rev=one&hash=two", "hash=two&rev=one")
                path.write_text(json.dumps(data));native["body_sha256"]=hashlib.sha256(path.read_bytes()).hexdigest()
            review["decisions"] = [review["decisions"][0]]
            with self.subTest(mode=mode), self.assertRaises(DepartmentEvidenceError):
                self.verify_pdf_archive(review)

    def test_pdf_summary_does_not_enable_seed_dom_or_strict_cv_mode(self):
        source, review = self.pdf_identity_fixture()
        with self.assertRaisesRegex(TeacherSyncError, "owned DOM"):
            _role_owned_entry(review["decisions"][0]["evidence"][0])
        _, strict = self.course_fixture(target=self.course_target)
        strict["decisions"][0]["target_legacy_course"]["selectors"].pop()
        strict["decisions"][0]["evidence"].append(deepcopy(review["decisions"][0]["evidence"][0]))
        with self.assertRaisesRegex(TeacherSyncError, "at least two"):
            self.resolve_identity(source, strict)

    def test_same_person_english_and_bilingual_contexts_need_no_invented_chinese(self):
        source, review = self.identity_fixture(chinese=True)
        uid, state = self.resolve_identity(source, review)
        self.assertEqual(uid, str(self.course_target.id))
        self.assertEqual(len(state["explained_source_contexts"]), 2)
        self.assertNotIn("例睿", review["decisions"][0]["evidence"][1]["owned_fields"]["name"])
        self.assertIn("例睿", review["decisions"][0]["evidence"][2]["owned_fields"]["name"])

    def test_declared_chinese_name_requires_at_least_one_owned_name_witness(self):
        source, review = self.identity_fixture()
        review["decisions"][0]["target_legacy_course"]["proof"]["chinese_name"] = "例睿"
        with self.assertRaisesRegex(TeacherSyncError, "Chinese name lacks"):
            self.resolve_identity(source, review)

    def test_any_contradicting_owned_chinese_name_still_refuses(self):
        source, review = self.identity_fixture(chinese=True)
        item = review["decisions"][0]["evidence"][2]
        item["owned_fields"]["name"] = item["owned_fields"]["name"].replace("例睿", "別人")
        item["excerpt"] = " ".join([item["owned_fields"]["name"], *item["owned_fields"]["title"]])
        with self.assertRaisesRegex(TeacherSyncError, "Chinese name or suffix differs"):
            self.resolve_identity(source, review)

    def test_one_raw_identity_without_cv_profile_or_matching_offering_unit(self):
        for multiple, alias in ((False, False), (True, True)):
            source, review = self.identity_fixture(multiple=multiple, alias=alias)
            uid, state = self.resolve_identity(source, review)
            self.assertEqual(uid, str(self.course_target.id))
            self.assertEqual(state["historical_teaching"], "retained_unverified")
            self.assertEqual(state["proof_kind"], IDENTITY_PROOF)
            self.assertEqual(len(state["explained_source_contexts"]), 2 if multiple else 1)
            self.assertEqual(len(review["decisions"][0]["target_legacy_course"]["selectors"]), 1)
            self.assertNotIn(self.course_target.department, review["decisions"][0]["evidence"][0]["excerpt"])
            self.assertTrue(all(not r.fields.get("profile_url") for r in source.records))

    def test_cv_mode_still_requires_two_exact_course_term_claims(self):
        source, review = self.identity_fixture()
        _, old = self.course_fixture(target=self.course_target)
        old["decisions"][0]["target_legacy_course"]["selectors"].pop()
        with self.assertRaisesRegex(TeacherSyncError, "at least two"):
            self.resolve_identity(source, old)

    def test_reason_and_offering_department_cannot_replace_owned_identity_anchor(self):
        source, review = self.identity_fixture()
        for patch in ({"institution": self.course_target.department}, {"position": "Invented role"},
                      {"institution": "Department"}, {"role_fields": ["name"]}, {"evidence_index": True}):
            changed = deepcopy(review); changed["decisions"][0]["target_legacy_course"]["proof"]["identity_anchor"].update(patch)
            with self.subTest(patch=patch), self.assertRaises(TeacherSyncError): self.resolve_identity(source, changed)

    def test_exact_boundary_proof_kind_derivation_and_types_are_required(self):
        source, review = self.identity_fixture()
        for patch in ({"historical_teaching": "verified"}, {"identity_reason": ""}, {"chinese_name": []}, {"unknown": "future"}):
            changed = deepcopy(review); changed["decisions"][0]["target_legacy_course"]["proof"].update(patch)
            with self.subTest(patch=patch), self.assertRaises(TeacherSyncError): self.resolve_identity(source, changed)
        changed = deepcopy(review); changed["decisions"][0]["target_legacy_course"]["proof"]["derivation_review"]["body_sha256"] = "0" * 64
        with self.assertRaisesRegex(TeacherSyncError, "independent review"):
            self.resolve_identity(source, changed)

    def test_alias_needs_literal_owned_quote_of_both_names_not_only_reason(self):
        source, review = self.identity_fixture()
        for patch in ({"quote": "Robin EXAMPLE"}, {"quote": "An invented explanation"}, {"name": "Other Person"},
                      {"name": "EXAMPLE Rui"}, {"field": "title"}, {"reason": ""}, {"evidence_index": True}):
            changed = deepcopy(review); changed["decisions"][0]["target_legacy_course"]["proof"]["english_aliases"][0].update(patch)
            with self.subTest(patch=patch), self.assertRaises(TeacherSyncError): self.resolve_identity(source, changed)
        changed = deepcopy(review); changed["decisions"][0]["target_legacy_course"]["proof"]["english_aliases"] = []
        with self.assertRaisesRegex(TeacherSyncError, "explicitly witnessed alias"):
            self.resolve_identity(source, changed)

    def test_each_adopted_context_needs_its_own_person_and_actual_observation(self):
        source, review = self.identity_fixture()
        for change in (lambda p: p["source_contexts"][1].update(owned_evidence_indices=[1]),
                       lambda p: p["source_contexts"].pop(),
                       lambda p: p["source_contexts"][0]["observation"].update(department="Other faculty"),
                       lambda p: p["source_contexts"][0]["selector"].update(row=True)):
            changed = deepcopy(review); change(changed["decisions"][0]["target_legacy_course"]["proof"])
            with self.subTest(change=change), self.assertRaises(TeacherSyncError): self.resolve_identity(source, changed)

    def test_owned_page_scope_receipt_and_official_host_are_not_optional(self):
        source, review = self.identity_fixture()
        for patch in ({"owned_scope": "whole_page"}, {"owner_locator": ""}, {"receipt_sha256": ""},
                      {"source_url": "https://example.edu/person"}, {"source_url": "https://polyu.edu.hk@other.example/person"},
                      {"source_url": []}, {"source_url": "https://[invalid"}):
            changed = deepcopy(review); changed["decisions"][0]["evidence"][0].update(patch)
            with self.subTest(patch=patch), self.assertRaises(TeacherSyncError): self.resolve_identity(source, changed)

    def test_unexplained_source_alias_and_duplicate_old_target_block_adoption(self):
        source, review = self.identity_fixture(extra_rows=[dict(name="Robin EXAMPLE", department="Other context")])
        with self.assertRaisesRegex(TeacherSyncError, "unexplained"):
            self.resolve_identity(source, review)
        source, review = self.identity_fixture()
        other = deepcopy(self.course_target); other.name = "Robin EXAMPLE"; other.department = "Unrelated faculty"
        with self.assertRaisesRegex(TeacherSyncError, "another existing Teacher"):
            self.resolve_identity(source, review, teachers={str(self.course_target.id): self.course_target, "other": other})

    def test_source_name_cannot_borrow_alias_attestation_from_another_context(self):
        source, review = self.identity_fixture()
        r = replace(source.records[0], name="EXAMPLE Rui")
        altered = replace(source, records=(r, *source.records[1:]))
        d = review["decisions"][0]; p = d["target_legacy_course"]["proof"]
        d["source_selectors"][0] = _source_selector(r); p["source_contexts"][0]["selector"] = _source_selector(r)
        p["explained_source_selectors"][0] = _source_selector(r)
        with self.assertRaisesRegex(TeacherSyncError, "its own reviewed entry"):
            self.resolve_identity(altered, review)

    def test_owned_email_and_personal_profile_reverse_owners_cannot_be_omitted(self):
        source, review = self.identity_fixture()
        profile = review["decisions"][0]["evidence"][0]["source_url"].rstrip("/")
        for key in (("email", "rui.owned@polyu.edu.hk"), ("profile_url", profile)):
            with self.subTest(key=key), self.assertRaisesRegex(TeacherSyncError, "another existing owner"):
                self.resolve_identity(source, review, owners={key: {"other"}})
        binding = SimpleNamespace(teacher_id="other", relation_key=profile + "/#contact", context_digest="0" * 64)
        with self.assertRaisesRegex(TeacherSyncError, "different context"):
            self.resolve_identity(source, review, bindings=[binding])

    def test_published_identifier_collision_and_source_binding_conflict_reject(self):
        source, review = self.identity_fixture(extra_rows=[dict(name="Other Person", email="rui.owned@polyu.edu.hk")])
        with self.assertRaisesRegex(TeacherSyncError, "conflicting published owners"):
            self.resolve_identity(source, review)
        source, review = self.identity_fixture(); record = source.records[0]
        binding = SimpleNamespace(teacher_id="other", relation_key=record.relation_key, context_digest=record.context_digest)
        with self.assertRaisesRegex(TeacherSyncError, "another teacher"):
            self.resolve_identity(source, review, bindings=[binding])

    def test_target_profile_or_reviewed_owner_state_drift_reject(self):
        source, review = self.identity_fixture(); _, state = self.resolve_identity(source, review)
        review["decisions"][0]["legacy_course_state"] = deepcopy(state)
        review["decisions"][0]["legacy_course_state"]["historical_teaching"] = "verified"
        with self.assertRaisesRegex(TeacherSyncError, "changed since compilation"):
            self.resolve_identity(source, review)
        self.course_target.office = "Administrator update"
        with self.assertRaisesRegex(TeacherSyncError, "projection is absent, changed"):
            self.resolve_identity(source, review)

    def test_compiled_feature_is_explicit_and_older_proof_does_not_get_new_feature(self):
        source, review = self.identity_fixture(); uid, state = self.resolve_identity(source, review)
        d = review["decisions"][0]
        d.update(teacher_id=uid, legacy_course_state=state, legacy_course_source_selectors=d["source_selectors"])
        self.assertIn(IDENTITY_FEATURE, teacher_review_features({"one": d}, {}))


class CourseIdentityReviewTests(CourseIdentityFixtureMixin, SourceMixin, TestCase):
    def setUp(self):
        super().setUp(); CatalogDatabaseIdentity.objects.get_or_create(singleton=1)

    def test_real_compile_apply_and_two_repeats_preserve_all_fields_course_and_uuid(self):
        source, review = self.identity_fixture(persist=True, chinese=True)
        course = Course.objects.create(subject_code="EX1000", title="Historical relation", department="OLD UNIT", term_year=2024, term_semester="spring")
        course.teachers.add(self.course_target)
        compiled = self.prepare_course(source, review); plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["changes"], []); self.assertEqual(len(plan["payload"]["bindings"]), 2)
        Teacher.objects.filter(pk=self.course_target.pk).update(rating_overall=8.5, rating_reviews_count=1)
        before = list(Teacher.objects.values()), list(Course.objects.values()), list(Course.teachers.through.objects.values())
        synchronize_teachers(compiled, reviewed_plan=plan)
        for repeated in (compiled, self.prepare_course(source, review)):
            p = build_teacher_plan(repeated)
            self.assertTrue(all(p["payload"][k] == [] for k in ("changes", "bindings", "observations")))
            synchronize_teachers(repeated, reviewed_plan=p)
        self.assertEqual(before, (list(Teacher.objects.values()), list(Course.objects.values()), list(Course.teachers.through.objects.values())))
        self.assertEqual(TeacherSourceBinding.objects.count(), 2)
        self.assertEqual(CatalogSyncChange.objects.filter(model_label="teachers.teacher").count(), 0)

    def test_pdf_identity_compile_apply_repeat_and_pdf_feature_guard(self):
        source, review = self.pdf_identity_fixture(persist=True)
        compiled = self.prepare_course(source, review)
        before = list(Teacher.objects.values())
        plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["changes"], [])
        synchronize_teachers(compiled, reviewed_plan=plan)
        for again in (compiled, self.prepare_course(source, review)):
            repeat = build_teacher_plan(again)
            self.assertTrue(all(repeat["payload"][k] == [] for k in ("changes", "bindings", "observations")))
            synchronize_teachers(again, reviewed_plan=repeat)
        self.assertEqual(before, list(Teacher.objects.values()))
        manifest = Path(self.directory.name) / f"compiled-{self.prepare_number}" / "manifest.json"
        value = json.loads(manifest.read_text())
        self.assertIn("review_official_identity_pdf_v1", value["required_features"])
        value["required_features"].remove("review_official_identity_pdf_v1");manifest.write_text(json.dumps(value))
        with self.assertRaises(TeacherSyncError): load_teacher_source(manifest)

    def test_missing_hold_capability_and_tampered_body_fail_closed(self):
        source, review = self.identity_fixture(persist=True)
        missing = deepcopy(review); missing["decisions"].pop()
        with self.assertRaisesRegex(TeacherSyncError, "22 explicit"):
            self.prepare_course(source, missing)
        self.prepare_course(source, review)
        path = Path(self.directory.name) / f"compiled-{self.prepare_number}" / "manifest.json"
        original = path.read_text(); manifest = json.loads(original)
        self.assertIn(IDENTITY_FEATURE, manifest["required_features"])
        manifest["required_features"].remove(IDENTITY_FEATURE); path.write_text(json.dumps(manifest))
        with self.assertRaises(TeacherSyncError): load_teacher_source(path)
        path.write_text(original)
        (path.parent / review["decisions"][0]["evidence"][0]["body_file"]).write_text("changed")
        with self.assertRaises(TeacherSyncError): load_teacher_source(path)

    def test_new_alias_target_or_identifier_owner_after_preview_refuses_without_write(self):
        source, review = self.identity_fixture(persist=True); compiled = self.prepare_course(source, review); plan = build_teacher_plan(compiled)
        other = Teacher.objects.create(name="Robin EXAMPLE", department="Other")
        with self.assertRaisesRegex(TeacherSyncError, "another existing Teacher"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        other.name = "Different Person"; other.email = "rui.owned@polyu.edu.hk"; other.save()
        with self.assertRaisesRegex(TeacherSyncError, "another existing owner"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(), 0); self.assertEqual(TeacherSourceBinding.objects.count(), 0)

    def test_owned_profile_foreign_context_after_preview_refuses_then_retries(self):
        source, review = self.identity_fixture(persist=True); compiled = self.prepare_course(source, review); plan = build_teacher_plan(compiled)
        other = Teacher.objects.create(name="Other Person")
        binding = TeacherSourceBinding.objects.create(namespace=source.namespace, teacher=other,
            relation_key=review["decisions"][0]["evidence"][0]["source_url"], context_digest="0" * 64)
        with self.assertRaisesRegex(TeacherSyncError, "different context"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(), 0)
        binding.delete(); synchronize_teachers(compiled, reviewed_plan=plan)

    def test_last_identity_ledger_failure_rolls_back_and_same_plan_retries(self):
        from teachers.services import teacher_sync
        source, review = self.identity_fixture(persist=True); compiled = self.prepare_course(source, review); plan = build_teacher_plan(compiled)
        original, calls = teacher_sync.record_change, []
        def fail_last(*args, **kwargs):
            result = original(*args, **kwargs); calls.append(1)
            if len(calls) == 4:
                raise RuntimeError("synthetic fourth identity ledger failure")
            return result
        before = list(Teacher.objects.values())
        with mock.patch.object(teacher_sync, "record_change", side_effect=fail_last), self.assertRaisesRegex(RuntimeError, "fourth identity"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(len(calls), 4); self.assertEqual(list(Teacher.objects.values()), before)
        self.assertEqual(CatalogSyncRun.objects.count(), 0); self.assertEqual(CatalogSyncChange.objects.count(), 0)
        self.assertEqual(TeacherSourceBinding.objects.count(), 0)
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncChange.objects.count(), 4)

    def test_identity_batch_cannot_include_unrelated_profile_updates(self):
        other = Teacher.objects.create(name="Another Person", email="another@polyu.edu.hk", title="Old title")
        source, review = self.identity_fixture(persist=True, extra_rows=[dict(name=other.name, email=other.email, title="New title")])
        compiled = self.prepare_course(source, review)
        with self.assertRaisesRegex(TeacherSyncError, "cannot contain any Teacher profile updates"):
            build_teacher_plan(compiled)
        other.refresh_from_db(); self.assertEqual(other.title, "Old title")


class CourseIdentityLockTests(CourseIdentityFixtureMixin, SourceMixin, TransactionTestCase):
    persist_evidence = lock_tests.TeacherIdentityLockTests.persist_evidence
    connection_state = lock_tests.TeacherIdentityLockTests.connection_state
    locks = lock_tests.TeacherIdentityLockTests.locks
    wait_for_blocked = lock_tests.TeacherIdentityLockTests.wait_for_blocked
    exercise_late_writer = lock_tests.TeacherIdentityLockTests.exercise_late_writer

    def setUp(self):
        super().setUp()
        if connections["default"].vendor != "postgresql":
            self.skipTest("Requires real PostgreSQL independent connections")
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Existing sentinel", email="old@example.org")
        self.outsider = Teacher.objects.create(name="Existing outsider")
        self.evidence = dict(test=self.id(), connections=[], locks=[], events=[]); self.addCleanup(self.persist_evidence)

    def test_new_reviewed_alias_owner_cannot_cross_fresh_locked_read(self):
        source, review = self.identity_fixture(persist=True); compiled = self.prepare_course(source, review)
        self.exercise_late_writer("course-identity-alias", lambda _: Teacher.objects.create(name="Robin EXAMPLE"), source=compiled)
        with self.assertRaisesRegex(TeacherSyncError, "another existing Teacher"):
            build_teacher_plan(compiled)

    def test_owned_anchor_profile_binding_cannot_cross_fresh_locked_read(self):
        source, review = self.identity_fixture(persist=True); compiled = self.prepare_course(source, review)
        self.exercise_late_writer("course-identity-anchor-owner", lambda _: TeacherSourceBinding.objects.create(
            namespace=source.namespace, binding_kind="profile", relation_key=review["decisions"][0]["evidence"][0]["source_url"],
            context_digest="0" * 64, teacher=self.outsider), source=compiled)
        with self.assertRaisesRegex(TeacherSyncError, "different context"):
            build_teacher_plan(compiled)
