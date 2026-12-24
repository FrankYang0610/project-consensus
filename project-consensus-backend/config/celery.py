"""Celery worker configuration and task discovery for Django."""
import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("project-consensus")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
