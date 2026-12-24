"""Actual PostgreSQL ownership writers cannot cross the fresh-plan window."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
import json, os, time
from unittest import mock

from django.core.management.base import CommandError
from django.db import connections, transaction
from django.test import TransactionTestCase
from core.catalog_sync import catalog_transaction
from core.models import CatalogDatabaseIdentity, CatalogSyncRun
from courses.models import Course
from teachers.models import Teacher, TeacherSourceBinding, TeacherAppointmentEvidence
from teachers.services import teacher_sync
from teachers.services.teacher_source import normalize_teacher
from teachers.tests.test_teacher_sync import SourceMixin


class TeacherIdentityLockTests(SourceMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        if connections['default'].vendor != 'postgresql':
            self.skipTest('Requires actual PostgreSQL independent connections and table locks')
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name='Ada Example', email='old@example.org', department='Science')
        self.outsider = Teacher.objects.create(name='Existing Outside Person', department='Outside')
        self.evidence = {'test': self.id(), 'connections': [], 'locks': [], 'events': []}
        self.addCleanup(self.persist_evidence)

    def persist_evidence(self):
        root = os.environ.get('CATALOG_CONCURRENCY_EVIDENCE_DIR')
        if root:
            path = Path(root)
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            (path/(self.id()+'.json')).write_text(json.dumps(self.evidence, indent=2, default=str)+'\n')

    def connection_state(self, role):
        with connections['default'].cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid(),current_database(),current_setting('transaction_isolation')")
            pid, database, isolation = cursor.fetchone()
        item = {'role': role, 'PID': pid, 'database': database, 'isolation': isolation,
                'at_utc': datetime.now(timezone.utc).isoformat()}
        self.evidence['connections'].append(item)
        return pid

    def source_for(self, label):
        row = {'name': self.teacher.name, 'email': label+'@example.org', 'department': self.teacher.department}
        record = normalize_teacher(row, namespace='test-polyu', file='teachers.json', row=0)
        return self.source([row], identity_decisions={record.source_key: {
            'teacher_id': str(self.teacher.pk), 'raw_digest': record.raw_digest,
            'reason': 'Synthetic finite review retaining the legacy mailbox.'}})

    def locks(self, pid):
        with connections['default'].cursor() as cursor:
            cursor.execute("SELECT relation::regclass::text,mode,granted FROM pg_locks WHERE pid=%s "
                           "AND relation IN ('teachers_teacher'::regclass,'teachers_teachersourcebinding'::regclass,'teachers_teacherappointmentevidence'::regclass) "
                           "ORDER BY relation,mode", [pid])
            result = [list(row) for row in cursor.fetchall()]
        self.evidence['locks'].append({'PID': pid, 'rows': result})
        return result

    def wait_for_blocked(self, pid, future):
        deadline = time.monotonic()+5
        while time.monotonic() < deadline:
            state = self.locks(pid)
            if any(mode=='RowExclusiveLock' and not granted for _,mode,granted in state):
                return
            self.assertFalse(future.done(), 'Real writer crossed the fresh ownership check')
            Event().wait(.02)
        self.fail('No actual waiting RowExclusiveLock was observed')

    def exercise_late_writer(self, label, operation, *, source=None):
        source = source or self.source_for(label)
        plan = teacher_sync.build_teacher_plan(source)
        ready, writer_pid = Event(), []
        original = teacher_sync.assert_reviewed_plan
        with ThreadPoolExecutor(max_workers=1) as executor:
            def write():
                try:
                    with connections['default'].cursor() as cursor:
                        cursor.execute("SET statement_timeout='10s'")
                    writer_pid.append(self.connection_state(label+' writer'))
                    ready.set()
                    with transaction.atomic():
                        operation(label)
                    self.evidence['events'].append({'label': label, 'writer_committed_at': datetime.now(timezone.utc).isoformat()})
                finally:
                    connections['default'].close()

            def after_fresh_read(reviewed, current):
                pid = self.connection_state(label+' importer')
                locks = self.locks(pid)
                self.assertIn(['teachers_teacher', 'ShareRowExclusiveLock', True], locks)
                self.assertIn(['teachers_teachersourcebinding', 'ShareRowExclusiveLock', True], locks)
                self.assertIn(['teachers_teacherappointmentevidence', 'ShareRowExclusiveLock', True], locks)
                future = executor.submit(write)
                futures.append(future)
                self.assertTrue(ready.wait(5))
                self.assertNotEqual(pid, writer_pid[0])
                self.wait_for_blocked(writer_pid[0], future)
                return original(reviewed, current)

            futures = []
            with mock.patch('teachers.services.teacher_sync.assert_reviewed_plan', side_effect=after_fresh_read):
                result = teacher_sync.synchronize_teachers(source, reviewed_plan=plan)
            self.assertEqual(result['postprocess_status'], 'completed')
            self.assertEqual(len(futures), 1)
            futures[0].result(timeout=12)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.email, 'old@example.org')
        self.evidence['events'].append({'label': label, 'catalog_completed': True})

    def test_late_outsider_update_is_blocked_until_commit(self):
        self.exercise_late_writer('late-update', lambda label: Teacher.objects.filter(pk=self.outsider.pk).update(email=label+'@example.org'))
        self.outsider.refresh_from_db()
        self.assertEqual(self.outsider.email, 'late-update@example.org')

    def test_late_new_teacher_insert_is_blocked_until_commit(self):
        self.exercise_late_writer('late-insert', lambda label: Teacher.objects.create(name='Fixture Insert Only', email=label+'@example.org'))
        self.assertEqual(Teacher.objects.filter(email='late-insert@example.org').count(), 1)

    def test_late_existing_binding_reassignment_is_blocked(self):
        source = self.source_for('late-rebind')
        # This is exactly the source binding read by the plan and referenced by
        # the new Observation, rather than an unrelated administration row.
        binding = TeacherSourceBinding.objects.create(**teacher_sync.build_teacher_plan(source)['payload']['bindings'][0])
        self.exercise_late_writer('late-rebind', lambda label: TeacherSourceBinding.objects.filter(pk=binding.pk).update(teacher_id=self.outsider.pk))
        binding.refresh_from_db()
        self.assertEqual(binding.teacher_id, self.outsider.pk)

    def test_late_new_binding_insert_is_blocked(self):
        self.exercise_late_writer('late-binding', lambda label: TeacherSourceBinding.objects.create(namespace='admin-fixture',
            relation_key=label, context_digest='new-context', binding_kind='profile', teacher=self.outsider, evidence={}))
        self.assertTrue(TeacherSourceBinding.objects.filter(namespace='admin-fixture', relation_key='late-binding').exists())

    def test_late_existing_observation_deletion_is_blocked_until_commit(self):
        source = self.source_for('late-observation')
        teacher_sync.synchronize_teachers(source, reviewed_plan=teacher_sync.build_teacher_plan(source))
        observed = TeacherAppointmentEvidence.objects.get()
        repeat_plan = teacher_sync.build_teacher_plan(source)
        self.assertEqual(repeat_plan['payload']['observations'], [])
        self.exercise_late_writer('late-observation',
            lambda label: TeacherAppointmentEvidence.objects.filter(pk=observed.pk).delete())
        # A later committed administrator edit is allowed. The native waiting
        # RowExclusiveLock proves deletion could not cross the reviewed window.
        self.assertFalse(TeacherAppointmentEvidence.objects.filter(pk=observed.pk).exists())

    def test_existing_writer_causes_nowait_rejection_then_safe_retry(self):
        def writer():
            Teacher.objects.filter(pk=self.outsider.pk).update(title='Fixture admin write')

        self.exercise_existing_lock(writer, 'RowExclusiveLock')

    def test_binding_maintenance_rejects_before_writing_then_replans(self):
        def maintenance():
            # This is the table lock taken by VACUUM and ANALYZE on PostgreSQL.
            with connections['default'].cursor() as cursor:
                cursor.execute('LOCK TABLE teachers_teachersourcebinding IN SHARE UPDATE EXCLUSIVE MODE')

        self.exercise_existing_lock(maintenance, 'ShareUpdateExclusiveLock')

    def exercise_existing_lock(self, operation, mode_wanted):
        source = self.source_for('already-writing')
        plan = teacher_sync.build_teacher_plan(source)
        ready, release, peer_pid = Event(), Event(), []
        with ThreadPoolExecutor(max_workers=1) as executor:
            def existing_writer():
                try:
                    with transaction.atomic():
                        peer_pid.append(self.connection_state('existing writer'))
                        operation()
                        ready.set()
                        assert release.wait(8)
                finally:
                    connections['default'].close()
            future = executor.submit(existing_writer)
            self.assertTrue(ready.wait(5))
            self.connection_state('rejected importer')
            self.assertTrue(any(mode==mode_wanted and granted for _,mode,granted in self.locks(peer_pid[0])))
            try:
                with self.assertRaisesRegex(CommandError, 'Teacher directory is being modified'):
                    teacher_sync.synchronize_teachers(source, reviewed_plan=plan)
                self.assertEqual(CatalogSyncRun.objects.count(), 0)
                self.assertEqual(TeacherSourceBinding.objects.count(), 0)
            finally:
                release.set()
            future.result(timeout=10)
        fresh = teacher_sync.build_teacher_plan(source)
        teacher_sync.synchronize_teachers(source, reviewed_plan=fresh)
        repeated = teacher_sync.build_teacher_plan(source)
        self.assertEqual(repeated['payload']['bindings'], [])
        self.assertEqual(repeated['payload']['observations'], [])

    def test_existing_repeatable_read_snapshot_is_rejected(self):
        source = self.source_for('repeatable')
        plan = teacher_sync.build_teacher_plan(source)
        with transaction.atomic():
            with connections['default'].cursor() as cursor:
                cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            main = self.connection_state('repeatable-read importer')
            self.assertFalse(Teacher.objects.filter(email='repeatable@example.org').exists())
            with ThreadPoolExecutor(max_workers=1) as executor:
                def committed_writer():
                    try:
                        pid = self.connection_state('repeatable-read peer writer')
                        Teacher.objects.filter(pk=self.outsider.pk).update(email='repeatable@example.org')
                        return pid
                    finally:
                        connections['default'].close()
                self.assertNotEqual(main, executor.submit(committed_writer).result(timeout=8))
            self.assertFalse(Teacher.objects.filter(email='repeatable@example.org').exists(), 'Fixture did not retain an old snapshot')
            with self.assertRaisesRegex(CommandError, 'requires READ COMMITTED'):
                teacher_sync.synchronize_teachers(source, reviewed_plan=plan)
            self.assertEqual(CatalogSyncRun.objects.count(), 0)

    def assert_existing_row_lock_rejected(self, kind):
        source = self.source_for('held-row-'+kind)
        initial = teacher_sync.build_teacher_plan(source)
        binding = TeacherSourceBinding.objects.create(**initial['payload']['bindings'][0])
        plan = teacher_sync.build_teacher_plan(source)
        ready, release, peer_pid = Event(), Event(), []
        with ThreadPoolExecutor(max_workers=1) as executor:
            def hold_row():
                try:
                    with transaction.atomic():
                        peer_pid.append(self.connection_state(kind+' FOR UPDATE owner'))
                        if kind == 'Teacher':
                            Teacher.objects.select_for_update().get(pk=self.teacher.pk)
                        else:
                            TeacherSourceBinding.objects.select_for_update().get(pk=binding.pk)
                        self.evidence['events'].append({'actual_FOR_UPDATE_acquired': kind})
                        ready.set()
                        assert release.wait(8)
                finally:
                    connections['default'].close()
            future = executor.submit(hold_row)
            self.assertTrue(ready.wait(5))
            main = self.connection_state(kind+' NOWAIT importer')
            self.assertNotEqual(main, peer_pid[0])
            self.assertTrue(any(mode=='RowShareLock' and granted for _,mode,granted in self.locks(peer_pid[0])))
            try:
                with self.assertRaisesRegex(CommandError, 'Teacher directory is being modified') as caught:
                    teacher_sync.synchronize_teachers(source, reviewed_plan=plan)
                self.assertEqual(getattr(caught.exception.__cause__.__cause__, 'sqlstate', None), '55P03')
                self.assertEqual(CatalogSyncRun.objects.count(), 0)
                self.assertEqual(TeacherAppointmentEvidence.objects.count(), 0)
                # A failed importer must release its SRE tables/advisory locks.
                self.assertFalse(any(mode=='ShareRowExclusiveLock' and granted for _,mode,granted in self.locks(main)))
            finally:
                release.set()
            future.result(timeout=10)
        teacher_sync.synchronize_teachers(source, reviewed_plan=teacher_sync.build_teacher_plan(source))

    def test_existing_teacher_for_update_row_rejects_without_deadlock(self):
        self.assert_existing_row_lock_rejected('Teacher')

    def test_existing_binding_for_update_row_rejects_without_fk_deadlock(self):
        self.assert_existing_row_lock_rejected('Binding')

    def test_reads_and_teacher_foreign_key_insert_remain_compatible(self):
        course = Course.objects.create(subject_code='LOCK1', title='Fixture course', term_year=2024, term_semester='spring')
        with catalog_transaction(protect_teacher_identity=True):
            Teacher.objects.select_for_update(no_key=True).get(pk=self.teacher.pk)
            main = self.connection_state('protected reader/FK importer')
            with ThreadPoolExecutor(max_workers=1) as executor:
                def reader_and_fk():
                    try:
                        with connections['default'].cursor() as cursor:
                            cursor.execute("SET statement_timeout='5s'")
                        pid = self.connection_state('reader/FK peer')
                        self.assertEqual(Teacher.objects.get(pk=self.teacher.pk).email, 'old@example.org')
                        Course.objects.get(pk=course.pk).teachers.add(self.teacher.pk)
                        return pid
                    finally:
                        connections['default'].close()
                self.assertNotEqual(main, executor.submit(reader_and_fk).result(timeout=7))
        self.assertEqual(list(course.teachers.values_list('pk', flat=True)), [self.teacher.pk])

    def legacy_source(self, **kwargs):
        from teachers.tests.test_teacher_legacy_seed import LegacySeedFixtureMixin
        source, review = LegacySeedFixtureMixin.legacy_fixture(self, **kwargs)
        return LegacySeedFixtureMixin.prepare_legacy(self, source, review)

    def test_legacy_seed_new_exact_projection_writer_waits_then_next_plan_rejects(self):
        from teachers.services.teacher_legacy_seed import CATALOG_FIELDS
        from teachers.services.teacher_source import TeacherSyncError
        source = self.legacy_source()
        projection = {field: getattr(self.legacy_target, field) for field in CATALOG_FIELDS}
        self.exercise_late_writer('legacy-duplicate', lambda label: Teacher.objects.create(**projection), source=source)
        self.assertEqual(TeacherSourceBinding.objects.filter(teacher=self.legacy_target).count(), 1)
        with self.assertRaisesRegex(TeacherSyncError, 'not unique'):
            teacher_sync.build_teacher_plan(source)

    def test_legacy_seed_empty_corroborating_owner_writer_waits(self):
        from teachers.services.teacher_source import TeacherSyncError
        source = self.legacy_source(corroborating={'orcid': '0000-0001-2345-6789'})
        self.exercise_late_writer('legacy-new-owner',
            lambda label: Teacher.objects.filter(pk=self.outsider.pk).update(orcid_id='0000-0001-2345-6789'), source=source)
        self.assertEqual(TeacherSourceBinding.objects.filter(teacher=self.legacy_target).count(), 1)
        with self.assertRaisesRegex(TeacherSyncError, 'another existing owner'):
            teacher_sync.build_teacher_plan(source)

    def test_legacy_seed_concurrent_review_and_rating_commit_are_preserved(self):
        from django.contrib.auth import get_user_model
        from courses.models import CourseReview
        source = self.legacy_source()
        course = Course.objects.create(subject_code='LEGACY1', title='Preserved course', term_year=2024,
            term_semester='spring', terms=[{'year': 2024, 'semester': 'spring'}])
        course.teachers.add(self.legacy_target)
        author = get_user_model().objects.create(username='legacy-seed-review-author')
        course_before = Course.objects.values().get(pk=course.pk)
        def review_and_aggregate(label):
            CourseReview.objects.create(course_id=course.pk, author_id=author.pk, overall_rating=8.5,
                content='A new user review while the catalogue sync is running', term_year=2024, term_semester='spring')
            Teacher.objects.filter(pk=self.legacy_target.pk).update(rating_reviews_count=1, rating_overall=8.5)
        self.exercise_late_writer('legacy-user-review', review_and_aggregate, source=source)
        self.legacy_target.refresh_from_db()
        self.assertEqual((self.legacy_target.rating_reviews_count, self.legacy_target.rating_overall), (1, 8.5))
        self.assertEqual(CourseReview.objects.get(course=course).content, 'A new user review while the catalogue sync is running')
        self.assertEqual(Course.objects.values().get(pk=course.pk), course_before)
        self.assertEqual(list(course.teachers.values_list('pk', flat=True)), [self.legacy_target.pk])
        repeat = teacher_sync.build_teacher_plan(source)
        self.assertEqual(repeat['payload']['changes'], [])
        self.assertEqual(repeat['payload']['bindings'], [])
        self.assertEqual(repeat['payload']['observations'], [])

    def course_provenance_source(self):
        from teachers.tests.test_teacher_legacy_course import LegacyCourseFixtureMixin
        source, review = LegacyCourseFixtureMixin.course_fixture(self)
        return LegacyCourseFixtureMixin.prepare_course(self, source, review)

    def test_course_provenance_new_projection_writer_waits_then_repreview_rejects(self):
        from teachers.services.teacher_source import TeacherSyncError
        source = self.course_provenance_source()
        self.exercise_late_writer('course-projection', lambda _: Teacher.objects.create(**self.course_values), source=source)
        self.assertEqual(TeacherSourceBinding.objects.filter(teacher=self.course_target).count(), 1)
        with self.assertRaisesRegex(TeacherSyncError, 'not unique'):
            teacher_sync.build_teacher_plan(source)

    def test_course_provenance_empty_cv_mail_owner_writer_waits(self):
        from teachers.services.teacher_source import TeacherSyncError
        source = self.course_provenance_source()
        self.exercise_late_writer('course-new-owner',
            lambda _: Teacher.objects.filter(pk=self.outsider.pk).update(email='rui.new@connect.polyu.hk'), source=source)
        with self.assertRaisesRegex(TeacherSyncError, 'another existing owner'):
            teacher_sync.build_teacher_plan(source)

    def test_course_personal_profile_other_context_insert_waits_then_repreview_rejects(self):
        from teachers.services.teacher_source import TeacherSyncError
        source = self.course_provenance_source()
        profile = source.records[0].relation_key
        self.exercise_late_writer('course-profile-context-insert', lambda _: TeacherSourceBinding.objects.create(
            namespace=source.namespace, relation_key=profile, context_digest='0' * 64, teacher=self.outsider), source=source)
        self.assertEqual(TeacherSourceBinding.objects.filter(teacher=self.course_target).count(), 1)
        self.assertEqual(TeacherSourceBinding.objects.filter(teacher=self.outsider).count(), 1)
        with self.assertRaisesRegex(TeacherSyncError, 'personal profile binding'):
            teacher_sync.build_teacher_plan(source)

    def test_course_personal_profile_other_context_reassignment_waits_then_repreview_rejects(self):
        from teachers.services.teacher_source import TeacherSyncError
        source = self.course_provenance_source()
        binding = TeacherSourceBinding.objects.create(namespace=source.namespace,
            relation_key=source.records[0].relation_key, context_digest='0' * 64, teacher=self.course_target)
        self.exercise_late_writer('course-profile-context-reassignment',
            lambda _: TeacherSourceBinding.objects.filter(pk=binding.pk).update(teacher=self.outsider), source=source)
        binding.refresh_from_db();self.assertEqual(binding.teacher_id, self.outsider.pk)
        with self.assertRaisesRegex(TeacherSyncError, 'personal profile binding'):
            teacher_sync.build_teacher_plan(source)

    def test_course_provenance_review_and_aggregate_are_preserved(self):
        from django.contrib.auth import get_user_model
        from courses.models import CourseReview
        source = self.course_provenance_source()
        course = Course.objects.create(subject_code='PROVENANCE1', title='Unchanged current graph', term_year=2025, term_semester='fall')
        course.teachers.add(self.course_target)
        author = get_user_model().objects.create(username='course-provenance-reviewer')
        before = Course.objects.values().get(pk=course.pk)
        def review_and_aggregate(_):
            CourseReview.objects.create(course=course, author=author, overall_rating=8,
                content='User content during identity synchronization', term_year=2025, term_semester='fall')
            Teacher.objects.filter(pk=self.course_target.pk).update(rating_reviews_count=1, rating_overall=8)
        self.exercise_late_writer('course-user-review', review_and_aggregate, source=source)
        self.course_target.refresh_from_db()
        self.assertEqual((self.course_target.rating_reviews_count, self.course_target.rating_overall), (1, 8))
        self.assertEqual(CourseReview.objects.get(course=course).content, 'User content during identity synchronization')
        self.assertEqual(Course.objects.values().get(pk=course.pk), before)
        self.assertEqual(list(course.teachers.values_list('pk', flat=True)), [self.course_target.pk])
        self.assertEqual(teacher_sync.build_teacher_plan(source)['payload']['changes'], [])
