import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import StringIO
from threading import Event
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections, transaction
from django.test import TransactionTestCase

from core.catalog_sync import compensation_plan
from core.management.commands.catalog_verify import snapshot
from core.models import CatalogSyncRun
from courses.models import Course, CourseReview, CourseVote
from courses.services import course_history
from courses.services.course_aggregates import rating_mismatches, recompute_course_aggregates_after_review_change
from courses.services.course_history import repair_history
from courses.services.course_sync import CourseSyncError, synchronize_courses
from courses.tests.test_course_release import CourseReleaseFixture, key
from teachers.models import Teacher


class CourseHistoryTests(CourseReleaseFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.row = {
            "subject_code": self.course.subject_code,
            "title": self.course.title,
            "initial_term": "20251",
            "evidence": {"20251": {"seed_index": 0, "staff": ["New Instructor"]}},
            "before": [[self.teacher.name, self.teacher.email, self.teacher.department]],
            "after": [key(self.b)],
            "catalog": {"department": ["Department A", "Department B"]},
            "reason": "assignment",
        }
        self.document.update(schema="course-update-v2", history=[self.row])

    def repair(self, reviewed=None, *, approve=()):
        src = self.load()
        return repair_history(src.path, src.sha256, reviewed=reviewed, approve_active=approve)

    def rated_review(self, score=9):
        user = get_user_model().objects.create_user(username="author")
        review = CourseReview.objects.create(
            author=user, course=self.course, overall_rating=score, term_year=2025,
            term_semester="fall", content="Do not copy this into a plan",
        )
        recompute_course_aggregates_after_review_change(course=self.course)
        return review

    def test_approved_review_stays_on_original_course_and_both_teacher_ratings_change(self):
        review = self.rated_review()
        CourseVote.objects.create(course=self.course, user=review.author, value="recommend")
        Course.objects.filter(pk=self.course.pk).update(rating_recommend_count=1)
        other = get_user_model().objects.create_user(username="reader")
        CourseReview.objects.create(
            author=other, course=self.course, only_text=True, content="No rating",
            term_year=2025, term_semester="fall",
        )
        recompute_course_aggregates_after_review_change(course=self.course)
        protected = list(CourseReview.objects.order_by("pk").values())
        self.assertEqual(self.repair()["payload"]["skipped"][0]["reason"], "user_activity")
        approved = [self.course.pk]
        plan = self.repair(approve=approved)
        self.assertNotIn(review.content, json.dumps(plan))
        self.assertEqual(plan["payload"]["counts"]["ratings_updated"], 2)
        self.assertEqual(plan["payload"]["changes"][0]["activity"]["reviews"], 2)
        with self.assertRaisesRegex(CommandError, "drift"):
            self.repair(plan)
        result = self.repair(plan, approve=approved)
        self.assertEqual(result["counts"]["active_courses"], 1)
        self.assertEqual(list(CourseReview.objects.order_by("pk").values()), protected)
        self.assertEqual(CourseVote.objects.get().course_id, self.course.pk)
        self.course.refresh_from_db()
        self.assertEqual((self.course.rating_score, self.course.rating_reviews_count), (9, 2))
        new = self.course.teachers.get()
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.rating_overall, self.teacher.rating_reviews_count), (None, 0))
        self.assertEqual((new.rating_overall, new.rating_reviews_count), (9, 1))
        self.assertEqual(self.repair()["already_applied"], result["run_id"])
        self.assertEqual(synchronize_courses(self.load()).counts["teacher_created"], 0)

    def test_refresh_weights_reviews_across_courses_for_both_existing_teachers(self):
        review = self.rated_review(10)
        self.b["kind"] = "existing"
        del self.b["directory_url"], self.b["title"]
        other = Teacher.objects.create(**{f: self.b[f] for f in ("name", "email", "department")})
        shared = Course.objects.create(subject_code="OTHER", title="Shared", term_year=2025, term_semester="fall")
        shared.teachers.add(self.teacher, other)
        CourseReview.objects.create(course=shared, author=review.author, overall_rating=2, content="Shared")
        user = get_user_model().objects.create_user(username="another")
        CourseReview.objects.create(course=shared, author=user, overall_rating=3, content="Also shared")
        recompute_course_aggregates_after_review_change(course=shared)
        approved = [self.course.pk]
        plan = self.repair(approve=approved)
        self.assertEqual(plan["payload"]["create"], {})
        self.repair(plan, approve=approved)
        self.teacher.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((self.teacher.rating_overall, self.teacher.rating_reviews_count), (2.5, 2))
        self.assertEqual((other.rating_overall, other.rating_reviews_count), (5, 3))
        self.assertEqual(rating_mismatches("default"), {"teachers": 0, "courses": 0, "votes": 0})

    def test_only_text_review_does_not_create_scores_or_allow_another_approval(self):
        user = get_user_model().objects.create_user(username="reader")
        CourseReview.objects.create(
            author=user, course=self.course, only_text=True, content="Text only",
            term_year=2025, term_semester="fall",
        )
        recompute_course_aggregates_after_review_change(course=self.course)
        approved = [self.course.pk]
        plan = self.repair(approve=approved)
        self.assertEqual(plan["payload"]["teacher_ratings"], {})
        result = self.repair(plan, approve=approved)
        self.assertEqual(self.repair(approve=approved)["already_applied"], result["run_id"])
        with self.assertRaisesRegex(CourseSyncError, "amend"):
            self.repair(approve=[self.teacher.pk])
        self.assertEqual(rating_mismatches("default")["teachers"], 0)

    def test_stale_vote_or_dimension_cannot_be_overwritten_by_roster_repair(self):
        self.rated_review()
        approved = [self.course.pk]
        plan = self.repair(approve=approved)
        Course.objects.filter(pk=self.course.pk).update(attr_difficulty="hard", rating_recommend_count=1)
        self.assertEqual(rating_mismatches("default"), {"courses": 1, "votes": 1, "teachers": 0})
        with self.assertRaisesRegex(CourseSyncError, "reconciliation"):
            self.repair(plan, approve=approved)
        self.assertFalse(CatalogSyncRun.objects.exists())
        self.assertEqual(self.course.teachers.get(), self.teacher)

    def test_approval_requires_matching_review_terms_uuid_and_unchanged_activity(self):
        review = self.rated_review()
        approved = [self.course.pk]
        with self.assertRaisesRegex(CourseSyncError, "uniquely match"):
            self.repair(approve=[self.teacher.pk])
        plan = self.repair(approve=approved)
        CourseReview.objects.filter(pk=review.pk).update(overall_rating=6)
        with self.assertRaisesRegex(CommandError, "drift"):
            self.repair(plan, approve=approved)
        for year in (None, 2024):
            CourseReview.objects.filter(pk=review.pk).update(term_year=year)
            with self.assertRaisesRegex(CourseSyncError, "term"):
                self.repair(approve=approved)
        self.assertFalse(CatalogSyncRun.objects.exists())
        self.assertEqual(self.course.teachers.get(), self.teacher)

    def test_reconciliation_failure_rolls_back_creation_roster_and_scores(self):
        self.rated_review()
        approved = [self.course.pk]
        plan = self.repair(approve=approved)
        with patch.object(course_history, "rating_mismatches", return_value={"teachers": 1}):
            with self.assertRaisesRegex(CourseSyncError, "reconciliation"):
                self.repair(plan, approve=approved)
        self.assertFalse(CatalogSyncRun.objects.exists())
        self.assertEqual(Teacher.objects.count(), 1)
        self.assertEqual(self.course.teachers.get(), self.teacher)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.rating_overall, 9)
        self.repair(plan, approve=approved)

    def test_cli_reuses_course_id_and_created_teacher_once_across_terms(self):
        source = self.load()
        with self.assertRaisesRegex(CourseSyncError, "repair_course_history"):
            synchronize_courses(source)
        plan = self.source_path("plan.json")

        def run(*args):
            output = StringIO()
            call_command(
                "repair_course_history", "--source", str(source.path),
                "--expected-sha256", source.sha256, "--json", *args, stdout=output,
            )
            return json.loads(output.getvalue())

        with self.assertRaises(CommandError):
            run("--apply")
        preview = run("--dry-run", "--plan-out", str(plan))
        self.assertEqual(preview["changes"][0]["course_id"], str(self.course.pk))
        self.assertEqual(preview["create"], {key(self.b): self.b})
        self.assertFalse(CatalogSyncRun.objects.exists())
        self.assertEqual(Teacher.objects.count(), 1)
        result = run("--apply", "--apply-plan", str(plan))
        self.assertEqual(result["counts"], preview["counts"])
        self.assertEqual(run("--dry-run")["already_applied"], result["run_id"])
        self.course.refresh_from_db()
        self.assertEqual(self.course.department, "Department B")
        new = Teacher.objects.get(name=self.b["name"])
        self.assertEqual(list(self.course.teachers.all()), [new])
        self.assertTrue(Teacher.objects.filter(pk=self.teacher.pk).exists())
        change = CatalogSyncRun.objects.get().changes.get(model_label="courses.course")
        self.assertEqual(change.before["teachers"], [str(self.teacher.pk)])
        self.assertEqual(change.after["teachers"], [str(new.pk)])
        self.assertTrue(any(
            row.get("field") == "teachers"
            for row in compensation_plan(result["run_id"])["payload"]["deferred"]
        ))
        for term in ("20253", "20261"):
            source = self.load(term)
            preview = synchronize_courses(source)
            self.assertEqual(preview.counts["teacher_created"], 0)
            self.apply(source, preview)
        self.course.refresh_from_db()
        self.assertEqual(self.course.terms[-1], {"year": 2026, "semester": "fall"})
        self.assertEqual(list(self.course.teachers.all()), [new])
        self.assertEqual(Course.objects.count(), 3)
        self.assertEqual(Teacher.objects.count(), 2)
        self.assertEqual(self.repair()["counts"]["course_updated"], 0)

    def test_unknown_can_only_be_unlinked_if_no_other_empty_group_exists(self):
        unknown = Teacher.objects.create(name="Unknown", department="Department A")
        self.course.teachers.set([unknown])
        self.row.update(reason="unlisted", before=[["Unknown", "", "Department A"]], after=[])
        self.row["evidence"]["20251"]["staff"] = []
        plan = self.repair()
        other = Course.objects.create(
            subject_code=" test123 ", title="Other title", term_year=2024, term_semester="spring"
        )
        self.assertEqual(self.repair()["payload"]["skipped"][0]["reason"], "identity_conflict")
        with self.assertRaisesRegex(CommandError, "drift"):
            self.repair(plan)
        other.teachers.add(self.teacher)
        self.repair(self.repair())
        self.assertFalse(self.course.teachers.exists())
        self.assertTrue(Teacher.objects.filter(pk=unknown.pk).exists())
        self.assertTrue(other.teachers.filter(pk=self.teacher.pk).exists())

    def test_full_history_and_exact_prior_owner_are_required(self):
        self.course.terms = [{"year": 2025, "semester": "fall"}, {"year": 2026, "semester": "spring"}]
        self.course.save(update_fields=["terms"])
        self.assertEqual(self.repair()["payload"]["skipped"][0]["reason"], "history_changed")
        self.row["evidence"]["20252"] = {"seed_index": 5, "staff": ["New Instructor"]}
        self.assertEqual(len(self.repair()["payload"]["changes"]), 1)
        self.row["before"][0][0] = "Near match"
        self.assertEqual(self.repair()["payload"]["skipped"][0]["reason"], "missing_or_ambiguous")

    def test_correct_variant_of_legacy_import_remains_untouched(self):
        self.row.update(before=[["Legacy account", "", "Department A"]], after=[key(self.a)], catalog={})
        payload = self.repair()["payload"]
        self.assertEqual(payload["already_correct"][0]["course_id"], str(self.course.pk))
        self.assertEqual(payload["changes"], [])
        self.assertEqual(payload["create"], {})

    def test_historical_variants_count_once_and_need_matching_evidence(self):
        section = self.document["terms"]["20253"]
        self.row["evidence"]["20253"] = {"seed_index": 1, "staff": ["New Instructor"]}
        section.update(history_variants={"TEST123": 0})
        self.assertEqual(self.load().history_variants, {"TEST123": 0})
        for invalid in ({"TEST123": 1}, {"HOLD234": 1}, {"OTHER": 0}):
            section["history_variants"] = invalid
            with self.assertRaisesRegex(CourseSyncError, "historical subject"):
                self.load()

    def test_plan_tampering_and_admin_changes_cannot_overwrite_data(self):
        plan = self.repair()
        edited = deepcopy(plan)
        edited["payload"]["changes"][0]["after"] = {}
        with self.assertRaisesRegex(CommandError, "fingerprint"):
            self.repair(edited)
        Course.objects.filter(pk=self.course.pk).update(department="Changed")
        with self.assertRaisesRegex(CommandError, "drift"):
            self.repair(plan)
        self.assertFalse(CatalogSyncRun.objects.exists())

    def test_verifier_requires_exact_plan_ledger_and_original_teacher_set(self):
        prior = snapshot("default")
        baseline = self.source_path("before.json")
        baseline.write_text(json.dumps(prior))
        result = self.repair(self.repair())
        args = [
            "catalog_verify", "--baseline", str(baseline), "--stage", "courses",
            "--api-base", "http://127.0.0.1:8003/api",
        ]
        run = ["--run", result["run_id"]]
        with patch("core.management.commands.catalog_verify.urlopen", side_effect=RuntimeError("HTTP reached")):
            with self.assertRaisesRegex(RuntimeError, "HTTP reached"):
                call_command(*args, *run, stdout=StringIO())
            with self.assertRaisesRegex(CommandError, "SQL reconciliation"):
                call_command(*args, stdout=StringIO())
            baseline.write_text(json.dumps({**prior, "course_teacher_links": []}))
            with self.assertRaisesRegex(CommandError, "SQL reconciliation"):
                call_command(*args, *run, stdout=StringIO())
            baseline.write_text(json.dumps(prior))
            self.course.teachers.add(self.teacher)
            with self.assertRaisesRegex(CommandError, "SQL reconciliation"):
                call_command(*args, *run, stdout=StringIO())
            self.course.teachers.remove(self.teacher)
            change = CatalogSyncRun.objects.get().changes.get(model_label="courses.course")
            change.before["teachers"] = []
            change.save(update_fields=["before"])
            with self.assertRaisesRegex(CommandError, "SQL reconciliation"):
                call_command(*args, *run, stdout=StringIO())

    def test_invalid_evidence_unsafe_fields_and_duplicate_requests_are_rejected(self):
        for mutation in (
            {"catalog": {"rating_score": ["0", "8"]}},
            {"catalog": {"terms": ["old", "new"]}},
            {"reason": "unlisted", "after": []},
            {"reason": "role"},
            {"after": [key(self.b), key(self.b)]},
            {"after": []},
            {"evidence": {}},
            {"evidence": {"20251": {"seed_index": -1, "staff": []}}},
        ):
            doc = deepcopy(self.document)
            doc["history"][0].update(mutation)
            with self.subTest(mutation=mutation), self.assertRaises(CourseSyncError):
                self.load(document=doc)
        self.document["history"].append(deepcopy(self.row))
        with self.assertRaisesRegex(CourseSyncError, "Duplicate history"):
            self.load()

    def test_any_existing_user_activity_protects_whole_record(self):
        user = get_user_model().objects.create_user(username="reader")
        CourseVote.objects.create(user=user, course=self.course, value=CourseVote.Value.RECOMMEND)
        self.assertEqual(self.repair()["payload"]["skipped"][0]["reason"], "user_activity")
        plan = self.repair()
        self.assertFalse(plan["payload"]["create"])
        self.repair(plan)
        self.assertEqual(list(self.course.teachers.all()), [self.teacher])
        self.assertEqual(CourseVote.objects.get().course_id, self.course.pk)
        self.assertEqual(Teacher.objects.count(), 1)
        self.assertFalse(CatalogSyncRun.objects.get().changes.exists())

    def test_aggregates_or_summary_protect_even_without_review_rows(self):
        for field, value in (
            ("rating_score", 7), ("deleted_reviews_count", 1), ("attr_gain", "high"),
            ("rating_not_recommend_count", 1), ("ai_summary", "Preserve me"),
        ):
            with self.subTest(field=field):
                Course.objects.filter(pk=self.course.pk).update(**{field: value})
                self.assertEqual(self.repair()["payload"]["skipped"][0]["reason"], "user_activity")
                Course.objects.filter(pk=self.course.pk).update(**{field: getattr(self.course, field)})

    def test_concurrent_uncommitted_review_then_committed_review_both_prevent_change(self):
        self.assertEqual(connection.vendor, "postgresql")
        user = get_user_model().objects.create_user(username="writing")
        plan = self.repair()
        inserted, finish = Event(), Event()

        def submit():
            try:
                with transaction.atomic():
                    CourseReview.objects.create(
                        course_id=self.course.pk, author_id=user.pk, overall_rating=8, content="Opinion"
                    )
                    inserted.set()
                    self.assertTrue(finish.wait(10))
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            request = pool.submit(submit)
            try:
                self.assertTrue(inserted.wait(10))
                with self.assertRaisesRegex(CourseSyncError, "fresh preview"):
                    self.repair(plan)
            finally:
                finish.set()
            request.result(timeout=10)
        with self.assertRaisesRegex(CommandError, "drift"):
            self.repair(plan)
        self.assertEqual(self.repair()["payload"]["skipped"][0]["reason"], "user_activity")
        self.assertEqual(CourseReview.objects.get().overall_rating, 8)
        self.assertEqual(list(self.course.teachers.all()), [self.teacher])
        self.assertFalse(CatalogSyncRun.objects.exists())

    def test_write_failure_rolls_back_and_cache_failure_is_reported_after_commit(self):
        plan = self.repair()
        with patch.object(course_history, "finalize_run", side_effect=RuntimeError("stop")):
            with self.assertRaisesRegex(RuntimeError, "stop"):
                self.repair(plan)
        self.assertEqual(list(self.course.teachers.all()), [self.teacher])
        self.assertEqual(Teacher.objects.count(), 1)
        self.assertFalse(CatalogSyncRun.objects.exists())
        with patch.object(course_history, "invalidate_catalog", side_effect=RuntimeError("cache")):
            with self.assertRaisesRegex(CommandError, "committed"):
                self.repair(plan)
        self.assertEqual(CatalogSyncRun.objects.get().postprocess_status, "failed")
        self.assertEqual(self.course.teachers.get().name, self.b["name"])
        with self.assertRaisesRegex(CommandError, "committed"):
            self.repair()
        with self.assertRaisesRegex(CourseSyncError, "repair_course_history"):
            synchronize_courses(self.load())
