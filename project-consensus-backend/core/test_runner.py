from importlib import import_module

from django.apps import apps
from django.db.migrations.operations.special import RunPython
from django.test.runner import DiscoverRunner


class CatalogUnitTestRunner(DiscoverRunner):
    """Only used through config.catalog_test_settings, never in deployment."""
    def setup_databases(self, **kwargs):
        operations = []
        for module in (
            "teachers.migrations.0002_import_teachers_from_database",
            "courses.migrations.0002_import_courses_from_database",
        ):
            for operation in import_module(module).Migration.operations:
                if isinstance(operation, RunPython):
                    operations.append((operation, operation.code))
                    operation.code = RunPython.noop
        try:
            databases = super().setup_databases(**kwargs)
        finally:
            for operation, code in operations:
                operation.code = code

        # NOWAIT must still reject actual writers and explicit maintenance.
        # Prevent background VACUUM/ANALYZE from racing unrelated unit tests
        # on these three disposable tables. Leave reused databases untouched.
        for connection, _, created in databases:
            if not created or self.keepdb or connection.vendor != "postgresql":
                continue
            with connection.cursor() as cursor:
                for name in ("Teacher", "TeacherSourceBinding", "TeacherAppointmentEvidence"):
                    table = connection.ops.quote_name(apps.get_model("teachers", name)._meta.db_table)
                    cursor.execute(f"ALTER TABLE {table} SET (autovacuum_enabled = false)")
        return databases
