from datetime import timedelta
from uuid import UUID

from django.test import TestCase
from django.utils import timezone

from courses.models import Course
from courses.services.course_get_other_teacher_courses import get_other_teacher_courses_for_course
from courses.services.course_get_teachers import teacher_summaries
from teachers.models import Teacher


class CourseDirectoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Legacy imports assign one timestamp to the whole batch. Insert in
        # reverse UUID order so a heap scan cannot supply the intended order.
        now = timezone.now()

        def course(key, code="ZZ100", *, score=0, reviews=0, days=0):
            return Course.objects.create(
                course_id=UUID(int=key), subject_code=code, title="Directory",
                department="Sci", term_year=2025, term_semester="fall",
                rating_score=score, rating_reviews_count=reviews,
                last_updated=now + timedelta(days=days),
            )

        cls.current = course(9)
        cls.highest = course(8, score=9)
        cls.reviewed = course(7, reviews=1)
        cls.recent = course(6, days=1)
        cls.joint = course(5)
        cls.single = course(4)
        cls.other_code = course(3, "AA101")

        cls.second = Teacher.objects.create(id=UUID(int=3), name="Chan", avatar_url="https://example.org/c")
        cls.first = Teacher.objects.create(id=UUID(int=2), name="Chan", avatar_url="https://example.org/b")
        cls.shared = Teacher.objects.create(id=UUID(int=1), name="Lee")
        cls.current.teachers.add(cls.shared)
        cls.joint.teachers.add(cls.second, cls.first, cls.shared)
        cls.single.teachers.add(cls.first)
        cls.other_code.teachers.add(cls.shared)

    def test_other_courses_keep_business_ranking_then_break_ties_by_id(self):
        rows = self.client.get(f"/api/courses/{self.current.pk}/").json()["otherTeacherCourses"]
        expected = [self.highest, self.reviewed, self.recent, self.single, self.joint]
        self.assertEqual([row["courseId"] for row in rows], [str(c.pk) for c in expected])
        self.assertEqual(rows[0]["teacherName"], "")

    def test_representative_prefers_a_non_shared_teacher_without_extra_queries(self):
        current = Course.objects.prefetch_related(teacher_summaries()).get(pk=self.current.pk)
        with self.assertNumQueries(2):
            alternatives = get_other_teacher_courses_for_course(current)
        joint = next(row for row in alternatives if row["courseId"] == str(self.joint.pk))
        self.assertEqual(joint["teacherAvatarUrl"], self.first.avatar_url)
        self.assertEqual(joint["coTeachers"], [
            {"id": str(t.pk), "name": t.name} for t in [self.shared, self.second]
        ])

    def test_teacher_courses_and_co_teachers_have_deterministic_order(self):
        rows = self.client.get(f"/api/teachers/{self.shared.pk}/courses/").json()
        expected = [self.other_code, self.joint, self.current]
        self.assertEqual([row["courseId"] for row in rows], [str(c.pk) for c in expected])
        self.assertEqual([t["id"] for t in rows[1]["coTeachers"]], [str(self.first.pk), str(self.second.pk)])
