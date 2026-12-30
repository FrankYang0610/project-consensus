"""Shared contract for offline, reviewed, additive catalog updates."""
from __future__ import annotations

import hashlib
import json
import os
import platform
from contextlib import contextmanager
from pathlib import Path

from django.apps import apps
from django.conf import settings as django_settings
from django.core.management.base import CommandError
from django.db import DatabaseError, connections, models, transaction
from django.db.migrations.exceptions import InconsistentMigrationHistory
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.operations.special import RunPython
from django.utils import timezone

from core.models import CatalogDatabaseIdentity, CatalogSyncChange, CatalogSyncRun


CATALOG_APPS = ("core", "teachers", "courses")
LEGACY_SEEDS = {
    ("teachers", "0002_import_teachers_from_database"): "Teacher",
    ("courses", "0002_import_courses_from_database"): "Course",
}


def canonical_json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def content_hash(value):
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def write_private(path, data):
    encoded = (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(encoded)
    return hashlib.sha256(encoded).hexdigest()


def code_version():
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for app in CATALOG_APPS:
        for path in sorted((root / app).rglob("*.py")):
            relative = path.relative_to(root)
            if "tests" in relative.parts or path.name == "tests.py" or path.name.startswith("test_"):
                continue
            digest.update(relative.as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def migration_state(database="default"):
    connection = connections[database]
    executor = MigrationExecutor(connection)
    try:
        executor.loader.check_consistent_history(connection)
    except InconsistentMigrationHistory as exc:
        raise CommandError(f"Inconsistent migration history: {exc}") from exc
    # Django checks dependency order but skips unknown migration records. An
    # older catalog release cannot safely interpret a newer database.
    loader = executor.loader
    missing = loader.applied_migrations.keys() - loader.disk_migrations.keys()
    for migration in loader.replacements.values():
        missing.difference_update(migration.replaces)
    unknown = sorted(f"{app}.{name}" for app, name in missing if app in CATALOG_APPS)
    if unknown:
        raise CommandError(f"Applied catalog migrations missing from this release: {', '.join(unknown)}")
    return executor, executor.migration_plan(loader.graph.leaf_nodes())


def _require_empty_seed_target(model, database, seed):
    if model._base_manager.using(database).exists():
        raise CommandError(
            f"Business data exists but {seed} is not applied; manual history reconciliation required."
        )


def check_pending_catalog_seeds(*, apps, using, plan, **kwargs):
    """Protect direct migrate calls, including deploy jobs without catalog_preflight."""
    from teachers.seed_guard import check_teacher_seed

    for migration, backwards in plan:
        key = migration.app_label, migration.name
        if backwards or key not in LEGACY_SEEDS:
            continue
        # The isolated unit-test runner substitutes RunPython.noop for both imports.
        if not any(isinstance(op, RunPython) and op.code is not RunPython.noop
                   for op in migration.operations):
            continue
        # If 0001 is also pending, this model doesn't exist in the historical registry yet.
        if apps.is_installed(migration.app_label):
            model = apps.get_model(migration.app_label, LEGACY_SEEDS[key])
            _require_empty_seed_target(model, using, ".".join(key))
        if migration.app_label == "teachers":
            try:
                check_teacher_seed()
            except (OSError, ValueError) as exc:
                raise CommandError(str(exc)) from exc


def ensure_catalog_ready(database="default"):
    executor, pending = migration_state(database)
    schema = CatalogSchema(database)
    for (app_label, migration), model_name in LEGACY_SEEDS.items():
        if (app_label, migration) in executor.loader.applied_migrations:
            continue
        model = apps.get_model(app_label, model_name)
        if model._meta.db_table in schema.tables:
            _require_empty_seed_target(model, database, f"{app_label}.{migration}")
    if pending:
        names = [f"{m.app_label}.{m.name}" for m, _ in pending]
        raise CommandError(f"Unapplied migrations: {', '.join(names)}. Run the approved forward schema deployment first.")
    errors = schema.errors()
    if errors:
        raise CommandError("Catalog schema mismatch: " + "; ".join(errors))
    database_identity(database)


class CatalogSchema:
    """Inspect each table once per command, even when comparing two migration states."""

    labels = (
        "core.CatalogDatabaseIdentity", "core.CatalogSyncRun", "core.CatalogSyncChange",
        "teachers.Teacher", "teachers.TeacherSourceBinding", "teachers.TeacherAppointmentEvidence",
        "courses.Course",
    )

    def __init__(self, database):
        self.connection = connections[database]
        self.tables = set(self.connection.introspection.table_names())
        self._definitions = {}

    def _definition(self, table):
        if table not in self._definitions:
            introspection = self.connection.introspection
            with self.connection.cursor() as cursor:
                if self.connection.vendor == "postgresql":
                    cursor.execute(
                        "SELECT column_name, character_maximum_length FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND table_name = %s", [table],
                    )
                    columns = dict(cursor.fetchall())
                else:
                    columns = {col.name: None for col in introspection.get_table_description(cursor, table)}
                constraints = introspection.get_constraints(cursor, table)
            self._definitions[table] = columns, constraints
        return self._definitions[table]

    def errors(self, registry=apps):
        errors = []
        for label in self.labels:
            try:
                model = registry.get_model(label)
            except LookupError:
                if registry is apps:
                    raise
                # Historical states exclude models introduced by pending migrations.
                continue
            errors.extend(self._model_errors(model._meta))
            if label == "courses.Course":
                errors.extend(self._model_errors(model.teachers.through._meta))
        return errors

    def _model_errors(self, meta):
        table = meta.db_table
        if table not in self.tables:
            yield f"missing {table}"
            return
        columns, constraints = self._definition(table)
        unique = {tuple(c["columns"]) for c in constraints.values() if c["unique"]}
        required = list(meta.unique_together)
        required.extend(c.fields for c in meta.constraints if isinstance(c, models.UniqueConstraint) and c.fields)
        required.extend((f.name,) for f in meta.local_fields if f.unique and not f.primary_key)
        for names in required:
            key = tuple(meta.get_field(name).column for name in names)
            if key not in unique:
                yield f"missing unique {table}({','.join(key)})"
        for field in meta.local_fields:
            column = field.column
            if column not in columns:
                yield f"missing {table}.{column}"
                continue
            maximum, actual = field.max_length, columns[column]
            if maximum is not None and actual is not None and actual < maximum:
                yield f"{table}.{column} capacity {actual} < required {maximum}"
            if field.primary_key and not any(c["primary_key"] and c["columns"] == [column] for c in constraints.values()):
                yield f"missing primary key {table}.{column}"
            if isinstance(field, models.ForeignKey) and field.db_constraint:
                target = (field.remote_field.model._meta.db_table, field.target_field.column)
                if not any(c["foreign_key"] == target and c["columns"] == [column] for c in constraints.values()):
                    yield f"missing foreign key {table}.{column}"


def database_identity(database="default"):
    try:
        identity = CatalogDatabaseIdentity.objects.using(database).get(singleton=1)
    except CatalogDatabaseIdentity.DoesNotExist as exc:
        raise CommandError("Missing catalog database identity; do not create it during a dry-run.") from exc
    # A restored copy retains UUIDs but is a different apply target. Bind the
    # reviewed plan to the connection endpoint as well, without exposing it.
    settings = connections[database].settings_dict
    endpoint = {key: str(settings.get(key, "")) for key in ("ENGINE", "NAME", "HOST", "PORT")}
    realm = os.environ.get("CATALOG_TARGET_REALM")
    if not realm:
        if not django_settings.DEBUG:
            raise CommandError("Production synchronization requires a persistent CATALOG_TARGET_REALM in deployment configuration; use a different value for every rehearsal.")
        realm = platform.node() + ":" + str(django_settings.BASE_DIR)
    endpoint["realm"] = realm
    return f"{identity.identity}:{content_hash(endpoint)[:24]}"


def plan_fingerprint(plan):
    return content_hash({key: value for key, value in plan.items() if key != "fingerprint"})


def seal_plan(kind, database, source, payload):
    plan = {
        "version": 1,
        "kind": kind,
        "database_identity": database_identity(database),
        "source": source,
        "code_version": code_version(),
        "payload": payload,
    }
    plan["fingerprint"] = plan_fingerprint(plan)
    return plan


def assert_reviewed_plan(reviewed, current):
    if not isinstance(reviewed, dict):
        raise CommandError("Reviewed plan must be a JSON object.")
    if reviewed.get("fingerprint") != plan_fingerprint(reviewed):
        raise CommandError("Reviewed plan fingerprint is invalid.")
    if reviewed != current:
        different = sorted(key for key in set(reviewed) | set(current) if reviewed.get(key) != current.get(key))
        raise CommandError(f"Reviewed plan drift: {', '.join(different)}. Generate and review a new plan on this database.")


@contextmanager
def catalog_transaction(database="default", *, protect_course_identity=False, protect_teacher_identity=False):
    try:
        with transaction.atomic(using=database):
            connection = connections[database]
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    if protect_teacher_identity:
                        # A table lock cannot refresh an existing RR snapshot.
                        cursor.execute("SHOW transaction_isolation")
                        if cursor.fetchone()[0] != "read committed":
                            raise CommandError("Teacher identity synchronization requires READ COMMITTED isolation.")
                    cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [729331860214])
                    if not cursor.fetchone()[0]:
                        raise CommandError("Another catalog synchronization is running.")
                    if protect_teacher_identity:
                        models = (apps.get_model("teachers", "Teacher"),
                                  apps.get_model("teachers", "TeacherSourceBinding"),
                                  apps.get_model("teachers", "TeacherAppointmentEvidence"))
                        tables = ", ".join(connection.ops.quote_name(model._meta.db_table) for model in models)
                        cursor.execute(f"LOCK TABLE {tables} IN SHARE ROW EXCLUSIVE MODE NOWAIT")
                    if protect_course_identity:
                        # Keep the existing Course M2M protection unchanged.
                        Course = apps.get_model("courses", "Course")
                        table = connection.ops.quote_name(Course.teachers.through._meta.db_table)
                        cursor.execute(f"LOCK TABLE {table} IN SHARE MODE")
            yield
    except DatabaseError as error:
        cause = error.__cause__
        if not protect_teacher_identity or (getattr(cause, "sqlstate", None) != "55P03"
                                            and getattr(cause, "pgcode", None) != "55P03"):
            raise
        # The atomic context has rolled back both table and NOWAIT row locks.
        raise CommandError("Teacher directory is being modified or locked for maintenance. Review a fresh plan after the lock clears.") from error


def begin_run(kind, plan, database="default"):
    return CatalogSyncRun.objects.using(database).create(kind=kind, plan=plan)


def record_change(run, model_label, object_id, before, after, evidence, database="default"):
    return CatalogSyncChange.objects.using(database).create(
        run=run, model_label=model_label.lower(), object_id=str(object_id),
        before=before, after=after, evidence=evidence,
    )


def finalize_run(run, counts, database="default", postprocess_status="pending"):
    run.counts = counts
    run.status = "applied"
    run.completed_at = timezone.now()
    run.postprocess_status = postprocess_status
    run.save(using=database, update_fields=["counts", "status", "completed_at", "postprocess_status"])


def commit_cache(run, callback, database="default"):
    """A cache failure does not undo a committed transaction."""
    def after_commit():
        try:
            callback()
        except Exception as exc:
            CatalogSyncRun.objects.using(database).filter(pk=run.pk).update(
                postprocess_status="failed", postprocess_error=type(exc).__name__,
            )
        else:
            CatalogSyncRun.objects.using(database).filter(pk=run.pk).update(
                postprocess_status="completed", postprocess_error="",
            )
    transaction.on_commit(after_commit, using=database)


def report_postprocess_failure(run_id, status, error):
    if status == "failed":
        raise CommandError(
            f"Database changes committed for run {run_id}, but cache processing failed ({error}). "
            "Repair the cache before continuing. Do not repeat the database update."
        )


COMPENSATABLE_FIELDS = {
    "teachers.teacher": frozenset({
        "title", "avatar_url", "phone", "office", "office_hours", "website_name",
        "website_url", "profile_url", "scholars_hub_url", "orcid_url", "scopus_url",
        "researcherid_url", "biography", "research_interests",
        "academic_and_professional_experience", "professional_qualifications",
        "tags", "languages", "years_experience",
    }),
    "courses.course": frozenset({
        "title", "department", "offering_department", "level", "credits",
        "teaching_type", "selection_category", "course_category",
    }),
}


def compensatable_fields(change):
    """Department compensation belongs only to its reviewed correction run."""
    if change.run.kind == "teacher_departments":
        if change.model_label.lower() != "teachers.teacher" or set(change.before) != {"department"} or set(change.after) != {"department"}:
            raise CommandError("Invalid department-only change ledger.")
        return frozenset({"department"})
    return COMPENSATABLE_FIELDS.get(change.model_label.lower(), frozenset())


def compensation_plan(run_id, database="default"):
    run = CatalogSyncRun.objects.using(database).get(pk=run_id)
    actions, deferred = [], []
    for change in run.changes.using(database).select_related("run").order_by("pk"):
        label = change.model_label.lower()
        allowed = compensatable_fields(change)
        if not change.before or not allowed:
            deferred.append({"change": change.pk, "reason": "Created object or evidence is retained; use a reviewed forward fix."})
            continue
        model = apps.get_model(label)
        obj = model._base_manager.using(database).get(pk=change.object_id)
        if label == "courses.course" and obj.merged_into_id:
            deferred.append({"change": change.pk, "reason": "Archived offering requires a reviewed forward fix."})
            continue
        restore, current = {}, {}
        for field, before in change.before.items():
            if field not in allowed:
                deferred.append({"change": change.pk, "field": field, "reason": "Protected field or term requires a reviewed forward fix."})
                continue
            if field in change.compensated_fields:
                continue
            later_owner = CatalogSyncChange.objects.using(database).filter(
                model_label=change.model_label, object_id=change.object_id, pk__gt=change.pk,
                after__has_key=field,
            ).exists()
            value = getattr(obj, field)
            if later_owner or value != change.after.get(field):
                deferred.append({"change": change.pk, "field": field, "reason": "Later sync or administrator change owns current value."})
                continue
            restore[field], current[field] = before, value
        if restore:
            actions.append({"change": change.pk, "model_label": label, "object_id": change.object_id, "before": current, "after": restore})
    return seal_plan("compensation", database, {"run_id": str(run.id)}, {"actions": actions, "deferred": deferred})


def apply_compensation(run_id, reviewed, database="default"):
    ensure_catalog_ready(database)
    with catalog_transaction(database):
        run = CatalogSyncRun.objects.using(database).select_for_update().get(pk=run_id)
        changes = list(run.changes.using(database).select_related("run").order_by("pk"))
        for change in changes:
            if change.before and compensatable_fields(change):
                model = apps.get_model(change.model_label)
                model._base_manager.using(database).select_for_update(no_key=True).get(pk=change.object_id)
        current = compensation_plan(run_id, database)
        assert_reviewed_plan(reviewed, current)
        compensation = begin_run("compensation", current, database)
        for action in current["payload"]["actions"]:
            model = apps.get_model(action["model_label"])
            model.objects.using(database).filter(pk=action["object_id"]).update(**action["after"])
            change = CatalogSyncChange.objects.using(database).get(pk=action["change"])
            change.compensated_fields = sorted(set(change.compensated_fields) | set(action["after"]))
            change.save(using=database, update_fields=["compensated_fields"])
            record_change(compensation, action["model_label"], action["object_id"], action["before"], action["after"], {"compensates": str(run.id)}, database)
        from django.core.cache import cache
        from courses.services.course_stats import COURSE_STATS_CACHE_KEY
        from teachers.services.teachers_stats import TEACHER_SEARCH_VERSION_KEY, TEACHER_STATS_CACHE_KEY

        # The default cache also holds verification codes and password reset sessions.
        keys = {"teachers.teacher": TEACHER_STATS_CACHE_KEY, "courses.course": COURSE_STATS_CACHE_KEY}
        actions = current["payload"]["actions"]
        affected_keys = {keys[action["model_label"]] for action in actions}
        if TEACHER_STATS_CACHE_KEY in affected_keys:
            affected_keys.add(TEACHER_SEARCH_VERSION_KEY)
        finalize_run(compensation, {"objects": len(actions)}, database,
                     postprocess_status="pending" if affected_keys else "not_required")
        if affected_keys:
            commit_cache(compensation, lambda: cache.delete_many(sorted(affected_keys)), database)
    compensation.refresh_from_db(using=database)
    return compensation
