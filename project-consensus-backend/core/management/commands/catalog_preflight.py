import hashlib
import json
from itertools import groupby
from pathlib import Path

import django
from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from core.catalog_sync import LEGACY_SEEDS, CatalogSchema, code_version, database_identity, migration_state
from core.models import CatalogDatabaseIdentity, CatalogSyncRun


def course_statistics(database, *, include_aliases=False):
    """Read each M2M row once. A course without a teacher still has an identity."""
    from courses.models import Course

    # During a forward deployment the live schema may predate the alias field.
    manager = Course.all_objects if include_aliases else Course.objects
    rows = (manager.using(database).order_by("pk")
            .values_list("pk", "subject_code", "teachers__pk").iterator())
    identities = {}
    links = 0
    for (pk, code), group in groupby(rows, key=lambda row: row[:2]):
        teachers = frozenset(teacher for _, _, teacher in group if teacher is not None)
        links += len(teachers)
        identities.setdefault((code.strip().upper(), teachers), []).append(str(pk))
    return {
        "duplicate_course_identities": [ids for ids in identities.values() if len(ids) > 1],
        "course_teacher_links": links,
    }


class Command(BaseCommand):
    help = "Read-only catalog deployment preflight; refuses inconsistent history or unexpected pending migrations."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")
        parser.add_argument("--allow-pending", action="append", default=[], metavar="APP.MIGRATION")
        parser.add_argument("--check-ratings", action="store_true", help="Reconcile stored scores and votes with reviews.")
        parser.add_argument("--json", action="store_true")

    def handle(self, *args, **options):
        database = options["database"]
        connection = connections[database]
        executor, pending = migration_state(database)
        schema = CatalogSchema(database)
        tables = schema.tables
        errors, stats = [], {}
        for (label, seed), model_name in LEGACY_SEEDS.items():
            model = apps.get_model(label, model_name)
            count = model._base_manager.using(database).count() if model._meta.db_table in tables else 0
            stats[label] = count
            if count and (label, seed) not in executor.loader.applied_migrations:
                errors.append(f"{label}.{seed} missing despite existing business data")
        pending_names = [f"{migration.app_label}.{migration.name}" for migration, backwards in pending]
        if any((m.app_label, m.name) in LEGACY_SEEDS for m, _ in pending):
            errors.append("Legacy seed imports are pending. Use the separate initialization workflow.")
        unexpected = set(pending_names) - set(options["allow_pending"])
        if unexpected:
            errors.append(f"Pending migrations not approved: {', '.join(sorted(unexpected))}")
        schema_errors = schema.errors()
        # Approval of future DDL cannot waive the schema already promised by
        # applied migration history. Django builds that state independently of
        # the current model classes, so planned new tables/capacity are allowed
        # while missing existing columns, FKs and constraints still fail.
        applied_state = executor._create_project_state(with_applied_migrations=True)
        applied_schema_errors = schema.errors(applied_state.apps)
        errors.extend(applied_schema_errors)
        if not pending:
            errors.extend(error for error in schema_errors if error not in errors)
        if options["check_ratings"]:
            if pending or errors:
                errors.append("Rating checks require the current schema.")
            else:
                from courses.services.course_aggregates import rating_mismatches
                stats["rating_mismatches"] = rating_mismatches(database)
                if any(stats["rating_mismatches"].values()):
                    errors.append("Stored rating or vote aggregates differ from their source records.")
        if stats.get("courses") and not applied_schema_errors:
            old_catalog = ("courses", "0004_course_offering_aliases") not in executor.loader.applied_migrations
            stats.update(course_statistics(database, include_aliases=old_catalog))
            if not old_catalog:
                from courses.models import Course

                stats["course_aliases"] = Course.all_objects.using(database).filter(merged_into__isnull=False).count()
                stats["courses"] -= stats["course_aliases"]
            duplicates = stats["duplicate_course_identities"]
            if duplicates:
                errors.append(f"{len(duplicates)} duplicate Course identities need review")
        for app, names in {"courses": ("CourseReview", "CourseReviewReply", "CourseReviewLike", "CourseReviewReplyLike", "CourseVote")}.items():
            for name in names:
                model = apps.get_model(app, name)
                if model._meta.db_table in tables:
                    stats[name] = model.objects.using(database).count()
        migration_files = {}
        for key, migration in sorted(executor.loader.disk_migrations.items()):
            module = __import__(migration.__module__, fromlist=["__file__"])
            path = Path(module.__file__)
            migration_files[".".join(key)] = hashlib.sha256(path.read_bytes()).hexdigest()
        with connection.cursor() as cursor:
            if connection.vendor == "postgresql":
                cursor.execute("SHOW server_version")
                server_version = cursor.fetchone()[0]
            else:
                server_version = connection.vendor
        identity = None
        if CatalogDatabaseIdentity._meta.db_table in tables and not applied_schema_errors:
            # core.0002 creates the empty table. Only core.0003 seeds its row.
            initializing = "core.0003_catalog_database_identity" in pending_names
            if initializing and not CatalogDatabaseIdentity.objects.using(database).exists():
                if CatalogSyncRun.objects.using(database).exists():
                    errors.append("Missing catalog identity despite existing sync runs.")
            else:
                identity = database_identity(database)
        report = {
            "django_version": django.get_version(), "database_alias": database,
            "database_vendor": connection.vendor, "server_version": server_version,
            "database_identity": identity, "applied_migrations": sorted(".".join(key) for key in executor.loader.applied_migrations),
            "pending_migrations": pending_names, "migration_file_sha256": migration_files,
            "statistics": stats, "errors": errors, "passed": not errors,
            "code_fingerprint": code_version(), "schema_differences_before_deployment": schema_errors,
            "required_applied_schema_errors": applied_schema_errors,
        }
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
        if errors:
            raise CommandError("Catalog preflight failed; see errors above.")
