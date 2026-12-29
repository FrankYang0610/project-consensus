"""SQL and real HTTP reconciliation for a private local rehearsal."""
import hashlib
import json
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import DateTimeField
from django.utils.dateparse import parse_datetime

from core.catalog_sync import content_hash
from courses.models import Course
from courses.serializers import CourseSerializer
from courses.services.course_aggregates import rating_mismatches
from courses.services.course_get_teachers import teacher_summaries
from courses.services.course_release import HISTORY_KIND
from teachers.models import Teacher
from teachers.serializers import TeacherSerializer


TEACHER_OWNED = {
    "title", "avatar_url", "phone", "office", "office_hours", "website_name",
    "website_url", "profile_url", "scholars_hub_url", "biography", "research_interests",
    "academic_and_professional_experience", "professional_qualifications", "tags",
    "languages", "years_experience", "orcid_id", "orcid_url", "scopus_id", "scopus_url",
    "researcherid_id", "researcherid_url", "updated_at",
}
COURSE_OWNED = {
    "title", "department", "offering_department", "level", "credits", "teaching_type",
    "selection_category", "course_category", "terms", "last_updated",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise CommandError(f"Unexpected HTTP redirect ({code}). Verify the configured API origin.")


urlopen = build_opener(NoRedirect).open


def normalized(value):
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder, ensure_ascii=False))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def ledger_value(obj, field):
    if field == "teachers" and isinstance(obj, Course):
        return sorted(str(pk) for pk in obj.teachers.values_list("pk", flat=True))
    value = getattr(obj, field)
    if isinstance(obj._meta.get_field(field), DateTimeField) and value is not None:
        return value.isoformat()
    return normalized(value)


def reviewed_history(run, database):
    """Resolve new instructor UUIDs from the same run as the sealed repair plan."""
    plan = run.plan
    unsigned = {key: value for key, value in plan.items() if key != "fingerprint"}
    if plan.get("kind") != HISTORY_KIND or plan.get("fingerprint") != content_hash(unsigned):
        raise CommandError(f"Invalid course history plan for run {run.pk}")
    created = dict(
        run.changes.using(database).filter(model_label="teachers.teacher", before={})
        .values_list("evidence__course_teacher", "object_id")
    )
    if created.keys() != plan["payload"]["create"].keys():
        raise CommandError(f"Missing or unexpected teacher creations for run {run.pk}")
    links = {
        row["course_id"]: {
            "before": sorted(row["before"].values()),
            "after": sorted(pk or created[key] for key, pk in row["after"].items()),
        }
        for row in plan["payload"]["changes"]
    }
    ratings = {
        created.get(key, key): delta for key, delta in plan["payload"].get("teacher_ratings", {}).items()
    }
    return links, ratings


def values_equal(actual, expected):
    if isinstance(actual, str) and isinstance(expected, str) and "T" in actual and "T" in expected:
        first, second = parse_datetime(actual), parse_datetime(expected)
        if first is not None and second is not None:
            return first == second
    return actual == expected


def fingerprint_logins(data):
    """Compare login fields without copying password hashes or login addresses into new snapshots."""
    for pk, row in data["auth.User"].items():
        for field in ("password", "username", "email", "first_name", "last_name"):
            # Older snapshots contained the original strings. Accept those on read only.
            if isinstance(row.get(field), str):
                row[field] = {"sha256": digest([pk, field, row[field]])}


def snapshot(database):
    data = {}
    labels = [
        "teachers.Teacher", "courses.Course", "courses.CourseReview",
        "courses.CourseReviewReply", "courses.CourseReviewLike",
        "courses.CourseReviewReplyLike", "courses.CourseVote",
    ]
    for app_label in ("accounts", "forum", "notifications", "wiki"):
        labels.extend(model._meta.label for model in apps.get_app_config(app_label).get_models() if model._meta.managed)
    labels.append("auth.User")
    for label in labels:
        model = apps.get_model(label)
        manager = Course.all_objects if model is Course else model.objects
        data[label] = {str(row[model._meta.pk.attname]): normalized(row) for row in manager.using(database).values()}
    fingerprint_logins(data)
    data["course_teacher_links"] = sorted([str(c), str(t)] for c, t in Course.teachers.through.objects.using(database).values_list("course_id", "teacher_id"))
    return data


def compare_fields(body, wanted, label, errors):
    for field, value in wanted.items():
        if field not in body or body[field] != value:
            errors.append(f"{label} HTTP field mismatch {field}")


def check_sample(fetch, url, params, key, sample_id, expected, errors, *, department=None):
    """A matching UUID must be present, including when it is on a later page."""
    seen = set()
    for page in range(1, 2 + (len(expected) - 1) // 100):
        data = fetch(url + "?" + urlencode({**params, "page_size": 100, "page": page}))
        for row in data["results"]:
            pk = str(row.get(key))
            if pk not in expected or pk in seen:
                errors.append(f"Unknown or repeated {key} {pk} in filtered response")
                continue
            seen.add(pk)
            compare_fields(row, expected[pk], f"filtered {pk}", errors)
            if department:
                actual = (row.get("department") or "").casefold()
                wanted = department.casefold()
                if key == "id":
                    matches = wanted in actual or wanted in (row.get("name") or "").casefold()
                else:
                    matches = wanted == actual
                if not matches:
                    errors.append(f"Department filter mismatch {pk}")
        if sample_id in seen or not data.get("next"):
            break
    if sample_id not in seen:
        errors.append(f"Missing known sample {sample_id} for {url} {list(params)}")


class Command(BaseCommand):
    help = "Compare SQL with actual HTTP pagination/details/search and protect baseline identities, relationships and user records."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")
        parser.add_argument("--api-base", required=True)
        parser.add_argument("--snapshot-out")
        parser.add_argument("--baseline")
        parser.add_argument("--stage", choices=["teachers", "courses"], default="teachers")
        parser.add_argument("--run", action="append", default=[], help="Applied run UUID; repeat for a sequence of term updates.")
        parser.add_argument("--json", action="store_true")

    def handle(self, *args, **options):
        database, base = options["database"], options["api_base"].rstrip("/") + "/"
        errors, report = [], {}
        current = snapshot(database)
        ownership, created, written = {}, set(), set()
        repairs, ratings, aliases = {}, {}, {}
        verify_ratings = False
        if options["run"]:
            from core.models import CatalogSyncChange, CatalogSyncRun
            runs = {row.pk: row for row in CatalogSyncRun.objects.using(database).filter(
                pk__in=options["run"]).only("kind", "status", "postprocess_status", "completed_at")}
            if len(runs) != len(set(options["run"])):
                raise CommandError("One or more requested sync runs do not exist.")
            for run in runs.values():
                if run.kind == HISTORY_KIND:
                    approved, scores = reviewed_history(run, database)
                    if options["stage"] != "courses" or repairs.keys() & approved.keys():
                        raise CommandError("Expected one course-stage history correction per existing course.")
                    repairs.update(approved)
                    for pair in run.plan["payload"].get("consolidations", []):
                        if pair["alias"] in aliases:
                            raise CommandError("A course cannot be consolidated twice.")
                        aliases[pair["alias"]] = pair
                    verify_ratings |= "teacher_ratings" in run.plan["payload"]
                    ratings.update(scores)
            errors.extend(
                f"Run {run.pk} has not completed successfully"
                for run in runs.values()
                if run.status != "applied" or not run.completed_at or run.postprocess_status not in {"completed", "not_required"}
            )
            changes = CatalogSyncChange.objects.using(database).filter(
                run_id__in=list(runs), model_label__in=("teachers.teacher", "courses.course")
            ).defer("evidence").order_by("pk")
            for change in changes.iterator():
                object_key = (change.model_label, change.object_id)
                run = runs[change.run_id]
                if change.model_label == "teachers.teacher" and "department" in change.after and change.before:
                    if (run.kind != "teacher_departments" or set(change.before) != {"department"}
                            or set(change.after) != {"department"}):
                        errors.append(f"Invalid teacher department change {change.pk}")
                if not change.before:
                    created.add(object_key)
                if change.model_label == "teachers.teacher" and {"rating_overall", "rating_reviews_count"} & change.after.keys():
                    if run.kind != HISTORY_KIND or change.object_id not in ratings:
                        errors.append(f"Unapproved rating change {change.pk}")
                for field, after in change.after.items():
                    key = (*object_key, field)
                    if field == "merged_into_id" and (run.kind != HISTORY_KIND or change.object_id not in aliases):
                        errors.append(f"Unapproved course alias {change.object_id}")
                    if change.model_label == "courses.course" and field == "teachers":
                        after = sorted(after)
                        if change.before and (run.kind != HISTORY_KIND or change.object_id not in repairs):
                            errors.append(f"Unapproved course teacher change {change.object_id}")
                    if field not in {"updated_at", "last_updated"}:
                        written.add(object_key)
                    if key in ownership and not values_equal(ownership[key]["after"], change.before.get(field)):
                        errors.append(f"Discontinuous ledger {change.model_label} {change.object_id} {field}")
                    first_before = ownership[key]["before"] if key in ownership else change.before.get(field)
                    ownership[key] = {"before": first_before, "after": after}
            links = {}
            for course_id, teacher_id in current["course_teacher_links"]:
                links.setdefault(course_id, []).append(teacher_id)
            for (label, object_id, field), values in ownership.items():
                row = current[apps.get_model(label)._meta.label].get(object_id, {})
                if label == "courses.course" and field == "teachers" and row:
                    actual = links.get(object_id, [])
                elif field in row:
                    actual = row[field]
                else:
                    errors.append(f"Missing ledger target {label} {object_id} {field}")
                    continue
                if isinstance(apps.get_model(label)._meta.get_field(field), DateTimeField):
                    actual = ledger_value(apps.get_model(label).objects.using(database).get(pk=object_id), field)
                if not values_equal(actual, values["after"]):
                    errors.append(f"Ledger after mismatch {label} {object_id} {field}")
            report["ledger_fields_checked"] = len(ownership)
            for course_id, expected in repairs.items():
                if ownership.get(("courses.course", course_id, "teachers")) != expected:
                    errors.append(f"Course history plan and ledger differ for {course_id}")
            report["approved_history_courses"] = len(repairs)
            for source, pair in aliases.items():
                expected = {"before": None, "after": pair["target"]}
                if ownership.get(("courses.course", source, "merged_into_id")) != expected:
                    errors.append(f"Missing or inconsistent course alias {source}")
                terms = ownership.get(("courses.course", pair["target"], "terms"))
                if not terms or terms["before"] != pair["before"] or terms["after"][:len(pair["after"])] != pair["after"]:
                    errors.append(f"Missing or inconsistent consolidated terms for {source}")
            report["approved_aliases"] = len(aliases)
            if verify_ratings:
                for pk, delta in ratings.items():
                    for field in ("rating_overall", "rating_reviews_count"):
                        expected = {side: delta[side][field] for side in ("before", "after")}
                        if ownership.get(("teachers.teacher", pk, field)) != expected:
                            errors.append(f"Rating plan and ledger differ for {pk} {field}")
                report["rating_mismatches"] = rating_mismatches(database)
                if any(report["rating_mismatches"].values()):
                    errors.append("Rating reconciliation failed.")
        report["statistics"] = {label: len(rows) for label, rows in current.items()}
        redirects = {}
        for pk, row in current["courses.Course"].items():
            target = row["merged_into_id"]
            if target:
                other = current["courses.Course"].get(target)
                if (not other or other["merged_into_id"] or other["subject_code"] != row["subject_code"]
                        or any(term not in other["terms"] for term in row["terms"])):
                    errors.append(f"Invalid alias or missing course terms for {pk}")
                redirects[pk] = target
        for label in ("courses.CourseReview", "courses.CourseVote"):
            if any(row["course_id"] in redirects for row in current[label].values()):
                errors.append(f"Archived offering has {label} activity")
        report["active_courses"] = len(current["courses.Course"]) - len(redirects)
        report["snapshot_sha256"] = digest(current)
        if options["snapshot_out"]:
            path = Path(options["snapshot_out"])
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(descriptor, "w") as stream:
                json.dump(current, stream, ensure_ascii=False)
        if options["baseline"]:
            before = json.loads(Path(options["baseline"]).read_text())
            if not isinstance(before, dict) or set(before) != set(current):
                raise CommandError("Baseline snapshot does not cover the expected tables and relationships.")
            fingerprint_logins(before)
            allowed = {"teachers.Teacher": TEACHER_OWNED}
            if options["stage"] == "courses":
                allowed["courses.Course"] = COURSE_OWNED
            differences = {}
            for label, rows in before.items():
                if label == "course_teacher_links":
                    old_links, new_links = set(map(tuple, rows)), set(map(tuple, current[label]))
                    old_courses = set(before["courses.Course"])
                    expected = old_links.copy()
                    prior = defaultdict(list)
                    for course_id, teacher_id in rows:
                        prior[course_id].append(teacher_id)
                    for course_id, sets in repairs.items():
                        if course_id not in old_courses or sorted(prior[course_id]) != sets["before"]:
                            errors.append(f"History baseline mismatch for {course_id}")
                        expected.difference_update((course_id, t) for t in sets["before"])
                        expected.update((course_id, t) for t in sets["after"])
                    lost = expected - new_links
                    unexpected_added = [link for link in new_links - expected if link[0] in old_courses]
                    if lost or unexpected_added:
                        errors.append(f"M2M removed={len(lost)} or existing Course links added={len(unexpected_added)}")
                    if options["stage"] == "teachers" and old_links != new_links:
                        errors.append("Teacher stage changed Course M2M")
                    continue
                changed = {}
                for object_id, values in rows.items():
                    now = current[label].get(object_id)
                    if now is None:
                        errors.append(f"Lost {label} {object_id}")
                        continue
                    if set(values) != set(now):
                        errors.append(f"Baseline field inventory mismatch {label} {object_id}")
                    fields = sorted(field for field, old in values.items() if field in now and now[field] != old)
                    if fields:
                        changed[object_id] = fields
                    unexpected = set(fields) - allowed.get(label, set())
                    if label == "courses.Course" and object_id in aliases:
                        unexpected.discard("merged_into_id")
                    if label == "teachers.Teacher" and object_id in ratings:
                        unexpected.difference_update(("rating_overall", "rating_reviews_count"))
                    if label == "teachers.Teacher" and ("teachers.teacher", object_id, "department") in ownership:
                        unexpected.discard("department")
                    if unexpected:
                        errors.append(f"Unexpected {label} {object_id} fields {sorted(unexpected)}")
                    if options["run"]:
                        for field in fields:
                            key = (label.lower(), object_id, field)
                            evidence = ownership.get(key)
                            # Automatically set timestamps belong only to an
                            # object with real, evidenced directory field writes.
                            timestamp = field in {"updated_at", "last_updated"}
                            if timestamp and key[:2] in written:
                                continue
                            if evidence is None:
                                errors.append(f"Unplanned baseline difference {label} {object_id} {field}")
                            elif normalized(evidence["before"]) != values[field] or not values_equal(now[field], normalized(evidence["after"])):
                                errors.append(f"Ledger does not explain baseline delta {label} {object_id} {field}")
                differences[label] = {"new": len(set(current[label]) - set(rows)), "changed": len(changed), "changed_fields": sum(map(len, changed.values()))}
                if options["stage"] == "teachers" and differences[label]["new"]:
                    errors.append(f"Teacher stage created {label}")
                if options["run"]:
                    errors.extend(
                        f"Unplanned created object {label} {object_id}"
                        for object_id in set(current[label]) - set(rows) if (label.lower(), object_id) not in created
                    )
            report["baseline_diff"] = differences

        if errors:
            report["http"] = []
            report["errors"] = errors
            report["passed"] = False
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
            raise CommandError(f"SQL reconciliation failed with {len(errors)} differences; HTTP validation was not started.")

        http_checks = []
        def fetch(url):
            parsed = urlsplit(url)
            origin = urlsplit(base)
            if (parsed.scheme, parsed.netloc) != (origin.scheme, origin.netloc):
                raise CommandError("Pagination attempted to leave the configured API origin")
            with urlopen(url, timeout=60) as response:
                if response.status != 200:
                    raise CommandError(f"HTTP {response.status} {parsed.path}")
                return json.load(response)

        for model, serializer, endpoint, key in (
            (Teacher, TeacherSerializer, "teachers", "id"),
            (Course, CourseSerializer, "courses", "courseId"),
        ):
            query = model.objects.using(database).all()
            if model is Course:
                query = query.prefetch_related(teacher_summaries())
            else:
                query = query.with_roster_source()
            expected = {}
            for obj in query.iterator(chunk_size=500):
                body = serializer(obj, context={"include_user_vote": False, "include_user_review": False, "include_other_teachers": False}).data
                expected[str(obj.pk)] = normalized(body)
            first = fetch(base + endpoint + "/?" + urlencode({"page_size": 100, "page": 1}))
            count = first.get("count")
            if count != len(expected):
                errors.append(f"{endpoint} API count {count} != SQL {len(expected)}")
            pages = [first]
            total_pages = max(1, (len(expected) + 99) // 100)
            with ThreadPoolExecutor(max_workers=4) as pool:
                pages.extend(pool.map(fetch, [base + endpoint + "/?" + urlencode({"page_size": 100, "page": page}) for page in range(2, total_pages + 1)]))
            seen = set()
            compared = 0
            for number, page in enumerate(pages, start=1):
                if (page.get("count") != len(expected) or bool(page.get("next")) != (number < total_pages)
                        or bool(page.get("previous")) != (number > 1)):
                    errors.append(f"{endpoint} invalid pagination metadata on page {number}")
                for body in page["results"]:
                    object_id = str(body[key])
                    if object_id in seen:
                        errors.append(f"{endpoint} duplicate paginated UUID {object_id}")
                    seen.add(object_id)
                    wanted = expected.get(object_id)
                    if wanted is None:
                        errors.append(f"{endpoint} unknown UUID {object_id}")
                        continue
                    compare_fields(body, wanted, f"{endpoint} {object_id}", errors)
                    compared += len(wanted)
            if seen != set(expected):
                errors.append(f"{endpoint} pagination coverage missing={len(set(expected)-seen)}")
            sample_ids = sorted(expected)[:3]
            if model is Course:
                for old, target in redirects.items():
                    detail = fetch(base + endpoint + "/" + old + "/")
                    compare_fields(detail, expected[target], f"course alias {old}", errors)
                report["aliases_checked"] = len(redirects)
            for object_id in sample_ids:
                detail = fetch(base + endpoint + "/" + object_id + "/")
                compare_fields(detail, expected[object_id], f"{endpoint} detail {object_id}", errors)
            if sample_ids:
                sample = expected[sample_ids[0]]
                search_value = sample["name"] if model is Teacher else sample["subjectCode"]
                url = base + endpoint + "/"
                check_sample(fetch, url, {"search": search_value}, key, sample_ids[0], expected, errors)
                if model is Teacher:
                    check_sample(fetch, url + "search-splink/", {"q": search_value}, key, sample_ids[0], expected, errors)
                # The course filter treats commas as separators.
                filtered_id = next((pk for pk in sorted(expected) if expected[pk].get("department")
                                    and (model is Teacher or "," not in expected[pk]["department"])), None)
                if filtered_id:
                    department = expected[filtered_id]["department"]
                    parameter = "q" if model is Teacher else "departments"
                    check_sample(fetch, url, {parameter: department}, key, filtered_id, expected, errors, department=department)
            http_checks.append({"endpoint": endpoint, "records": len(seen), "pages": total_pages, "fields_checked": compared, "details_checked": len(sample_ids)})
        report["http"] = http_checks
        report["errors"] = errors
        report["passed"] = not errors
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
        if errors:
            raise CommandError(f"Reconciliation failed with {len(errors)} differences.")
