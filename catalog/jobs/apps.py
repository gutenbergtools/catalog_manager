from django.apps import AppConfig


class JobsConfig(AppConfig):
    name = "catalog.jobs"
    label = "jobs"
    verbose_name = "Job queue"
    default_auto_field = "django.db.models.BigAutoField"
