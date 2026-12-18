import uuid

from django.db import models


class CatalogDatabaseIdentity(models.Model):
    """Stable identity for plans; created by migration, never by a dry-run."""

    singleton = models.PositiveSmallIntegerField(primary_key=True, default=1)
    identity = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)


class CatalogSyncRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=32)
    status = models.CharField(max_length=32, default="applying")
    plan = models.JSONField()
    counts = models.JSONField(default=dict)
    postprocess_status = models.CharField(max_length=32, default="pending")
    postprocess_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True)


class CatalogSyncChange(models.Model):
    run = models.ForeignKey(CatalogSyncRun, on_delete=models.PROTECT, related_name="changes")
    model_label = models.CharField(max_length=100)
    object_id = models.CharField(max_length=128)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    evidence = models.JSONField(default=dict)
    compensated_fields = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["model_label", "object_id"], name="catalog_change_object_idx")]
