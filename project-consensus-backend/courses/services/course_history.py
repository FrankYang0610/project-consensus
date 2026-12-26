"""One reviewed, forward-only correction batch before normal term synchronization."""

from collections import Counter, defaultdict
from dataclasses import fields

from django.db import OperationalError, connections
from django.db.models import Exists, OuterRef
from django.db.models.functions import Trim, Upper

from core.catalog_sync import (
    assert_reviewed_plan,
    begin_run,
    catalog_transaction,
    commit_cache,
    content_hash,
    ensure_catalog_ready,
    finalize_run,
    report_postprocess_failure,
    seal_plan,
)
from core.models import CatalogSyncChange
from courses.models import Course, CourseReview, CourseVote
from courses.services.course_aggregates import rating_mismatches, teacher_rating_changes
from courses.services.course_release import (
    HISTORY_KIND,
    HISTORY_SCHEMA,
    IDENTITY,
    PROFILE,
    CourseSyncError,
    history_receipt,
    resolve_teachers,
    validate_release,
)
from courses.services.course_sync import (
    CourseMetadata,
    invalidate_catalog,
    parse_academic_term,
    read_course_file,
)
from teachers.models import Teacher


def _protect_history(database):
    # Also guard the absence of a teacherless course or an uncommitted review.
    # A row lock on an existing course cannot protect either absence.
    connection = connections[database]
    if connection.vendor == "postgresql":
        tables = ", ".join(
            connection.ops.quote_name(model._meta.db_table)
            for model in (Course, Course.teachers.through, CourseReview, CourseVote)
        )
        try:
            with connection.cursor() as cursor:
                cursor.execute(f"LOCK TABLE {tables} IN SHARE MODE NOWAIT")
        except OperationalError as error:
            cause = error.__cause__
            if getattr(cause, "sqlstate", None) != "55P03" and getattr(cause, "pgcode", None) != "55P03":
                raise
            raise CourseSyncError(
                "Courses, instructors, reviews or votes are being modified. Retry with a fresh preview."
            ) from error


def _has_activity(course):
    return any((
        course.has_review, course.has_vote,
        course.rating_score, course.rating_reviews_count, course.deleted_reviews_count,
        course.rating_recommend_count, course.rating_not_recommend_count,
        course.attr_difficulty, course.attr_workload, course.attr_grading, course.attr_gain,
        course.ai_summary,
    ))


def _term_guard(course, row):
    original = {"year": course.term_year, "semester": course.term_semester}
    expected = [parse_academic_term(t).as_dict() for t in row["evidence"]]
    terms = course.terms or [original]
    return (
        original == parse_academic_term(row["initial_term"]).as_dict()
        and isinstance(course.terms, list) and len(terms) == len(expected)
        and all(term in terms for term in expected)
    )


def _review_evidence(course, row, database):
    """Seal review attribution without storing authors or review text in the catalog ledger."""
    reviews = list(course.reviews.using(database).order_by("pk").values(
        "pk", "term_year", "term_semester", "only_text", "overall_rating", "updated_at"
    ))
    terms = [parse_academic_term(term).as_dict() for term in row["evidence"]]
    if not reviews or any(
        {"year": review["term_year"], "semester": review["term_semester"]} not in terms
        for review in reviews
    ):
        raise CourseSyncError(f"{course.pk}: every review needs a term covered by the historical roster.")
    votes = list(course.votes.using(database).order_by("pk").values_list("pk", "value"))
    for review in reviews:
        review["pk"] = str(review["pk"])
        review["updated_at"] = review["updated_at"].isoformat()
    return {
        "reviews": len(reviews), "votes": len(votes),
        "sha256": content_hash({"reviews": reviews, "votes": votes}),
    }


def _build_plan(document, sha, database, approve_active):
    teachers = document["teachers"]
    targets = resolve_teachers(teachers, database)
    owners = Counter(
        Teacher.objects.using(database).values_list(*IDENTITY)
    )
    courses = (
        Course.objects.using(database)
        .annotate(
            code=Upper(Trim("subject_code")),
            has_review=Exists(CourseReview.objects.filter(course_id=OuterRef("pk"))),
            has_vote=Exists(CourseVote.objects.filter(course_id=OuterRef("pk"))),
        )
        .filter(code__in={r["subject_code"] for r in document["history"]})
        .prefetch_related("teachers")
        .order_by("pk")
    )
    by_identity = defaultdict(list)
    for course in courses:
        people = sorted([t.name, t.email, t.department] for t in course.teachers.all())
        keys = tuple(sorted(content_hash(person)[:16] for person in people))
        by_identity[course.code, keys].append((course, people))

    changes, skipped, correct = [], [], []
    create = set()
    for i, row in enumerate(document["history"]):
        code = row["subject_code"]
        before = tuple(sorted(content_hash(person)[:16] for person in row["before"]))
        after = tuple(sorted(row["after"]))
        matches = by_identity[code, before]
        ref = {"index": i, "code": code}
        if not matches and len(by_identity[code, after]) == 1:
            candidate, _ = by_identity[code, after][0]
            if (candidate.title == row["title"] and _term_guard(candidate, row)
                    and all(getattr(candidate, f) == v[1] for f, v in row["catalog"].items())):
                correct.append({**ref, "course_id": str(candidate.pk)})
                continue
        if len(matches) != 1 or any(owners[tuple(t)] != 1 for t in row["before"]):
            skipped.append({**ref, "reason": "missing_or_ambiguous"})
            continue
        course, people = matches[0]
        ref["course_id"] = str(course.pk)
        if (people != sorted(row["before"]) or course.title != row["title"]
                or not _term_guard(course, row)
                or any(getattr(course, field) != pair[0] for field, pair in row["catalog"].items())):
            skipped.append({**ref, "reason": "history_changed"})
            continue
        if _has_activity(course) and str(course.pk) not in approve_active:
            skipped.append({**ref, "reason": "user_activity"})
            continue
        if by_identity[code, after]:
            skipped.append({**ref, "reason": "identity_conflict"})
            continue
        if str(course.pk) in approve_active:
            ref["activity"] = _review_evidence(course, row, database)

        current = {
            content_hash([t.name, t.email, t.department])[:16]: str(t.pk)
            for t in course.teachers.all()
        }
        final = {}
        for key in after:
            if key in current:
                final[key] = current[key]
            elif targets[key]:
                final[key] = str(targets[key].pk)
            else:
                final[key] = None
                create.add(key)
        changes.append({
            **ref, "before": current, "after": final, "review": row,
            "additions": {k: teachers[k] for k in after if k not in current},
        })

    payload = {
        "changes": changes,
        "skipped": skipped,
        "already_correct": correct,
        "create": {key: teachers[key] for key in sorted(create)},
        "counts": {"course_updated": len(changes), "teacher_created": len(create),
                   "skipped": len(skipped), "already_correct": len(correct)},
    }
    if approve_active:
        approved = [change for change in changes if "activity" in change]
        if {c["course_id"] for c in approved} != approve_active:
            raise CourseSyncError("An approved course does not uniquely match a reviewed correction.")
        payload["teacher_ratings"] = teacher_rating_changes(database, approved)
        payload["counts"].update(active_courses=len(approved), ratings_updated=len(payload["teacher_ratings"]))
    return seal_plan(HISTORY_KIND, database, {"sha256": sha, **document["source"]}, payload)


def _write(plan, run, database):
    payload = plan["payload"]
    ledger = []
    created = {}
    for key, person in payload["create"].items():
        values = {f: person[f] for f in (*IDENTITY, *PROFILE) if f in person}
        teacher = Teacher.objects.using(database).create(**values)
        created[key] = str(teacher.pk)
        ledger.append(CatalogSyncChange(
            run=run, model_label="teachers.teacher", object_id=teacher.pk,
            after=values, evidence={"course_teacher": key, "source": person},
        ))

    through = Course.teachers.through
    obsolete, additions = {}, []
    for change in payload["changes"]:
        pk, row = change["course_id"], change["review"]
        before = set(change["before"].values())
        after = {value or created[key] for key, value in change["after"].items()}
        obsolete[pk] = before - after
        additions.extend(through(course_id=pk, teacher_id=t) for t in after - before)
        catalog = {field: pair[1] for field, pair in row["catalog"].items()}
        if catalog:
            Course.objects.using(database).filter(pk=pk).update(**catalog)
        ledger.append(CatalogSyncChange(
            run=run, model_label="courses.course", object_id=pk,
            before={"teachers": sorted(before), **{k: v[0] for k, v in row["catalog"].items()}},
            after={"teachers": sorted(after), **catalog},
            evidence={"review": row, "additions": change["additions"]},
        ))

    links = through.objects.using(database)
    removed = [
        pk for pk, course, teacher in links.filter(course_id__in=obsolete)
        .values_list("pk", "course_id", "teacher_id")
        if str(teacher) in obsolete[str(course)]
    ]
    if len(removed) != sum(map(len, obsolete.values())):
        raise CourseSyncError("Historical teacher links changed while applying the plan.")
    links.filter(pk__in=removed).delete()
    links.bulk_create(additions, batch_size=500)
    if "teacher_ratings" in payload:
        for key, delta in payload["teacher_ratings"].items():
            pk = created.get(key, key)
            Teacher.objects.using(database).filter(pk=pk).update(**delta["after"])
            ledger.append(CatalogSyncChange(
                run=run, model_label="teachers.teacher", object_id=pk,
                evidence={"derived_from": "course_reviews"}, **delta,
            ))
        mismatches = rating_mismatches(database)
        if any(mismatches.values()):
            raise CourseSyncError(f"Rating reconciliation failed: {mismatches}.")
    CatalogSyncChange.objects.using(database).bulk_create(ledger, batch_size=200)


def repair_history(source, expected_sha256, *, database="default", reviewed=None, approve_active=()):
    ensure_catalog_ready(database)
    _, sha, document = read_course_file(source, expected_sha256)
    if not isinstance(document, dict) or document.get("schema") != HISTORY_SCHEMA:
        raise CourseSyncError("Expected a reviewed course release with historical corrections.")
    validate_release(document, {f.name for f in fields(CourseMetadata)})
    approved = set(map(str, approve_active))
    previous = history_receipt(sha, database)
    if previous:
        report_postprocess_failure(previous.pk, previous.postprocess_status, previous.postprocess_error)
        if previous.postprocess_status != "completed":
            raise CourseSyncError(f"Cache processing is incomplete for history run {previous.pk}.")
        if approved and approved != {
            row["course_id"] for row in previous.plan["payload"]["changes"] if "activity" in row
        }:
            raise CourseSyncError("Cannot amend approvals on an applied release. Prepare a forward correction.")
        return {"already_applied": str(previous.pk), "counts": {"course_updated": 0, "teacher_created": 0},
                "previous_counts": previous.counts}
    if reviewed is None:
        return _build_plan(document, sha, database, approved)

    with catalog_transaction(database, protect_teacher_identity=True):
        _protect_history(database)
        if history_receipt(sha, database):
            raise CourseSyncError("History already processed. Preview this release again.")
        plan = _build_plan(document, sha, database, approved)
        assert_reviewed_plan(reviewed, plan)
        run = begin_run(HISTORY_KIND, plan, database)
        _write(plan, run, database)
        finalize_run(run, plan["payload"]["counts"], database)
        commit_cache(run, invalidate_catalog, database)
    run.refresh_from_db(using=database)
    report_postprocess_failure(run.pk, run.postprocess_status, run.postprocess_error)
    return {"run_id": str(run.pk), "counts": run.counts, "fingerprint": plan["fingerprint"]}
