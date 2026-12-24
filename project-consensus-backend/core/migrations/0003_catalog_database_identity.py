import uuid

from django.db import migrations


def initialize_identity(apps, schema_editor):
    Identity = apps.get_model("core", "CatalogDatabaseIdentity")
    Identity.objects.using(schema_editor.connection.alias).get_or_create(
        singleton=1, defaults={"identity": uuid.uuid4()},
    )


class Migration(migrations.Migration):
    dependencies = [("core", "0002_catalog_sync")]
    operations = [migrations.RunPython(initialize_identity, migrations.RunPython.noop)]
