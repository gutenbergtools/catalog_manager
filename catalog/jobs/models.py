"""Durable job records.

The API is the queue. Workers claim jobs, run gitpull on their own host, and
report the result. This table holds the job state and history.
"""

from django.db import models


class Job(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued"
        RUNNING = "running"
        SUCCEEDED = "succeeded"
        FAILED = "failed"

    #: Short task family, for example ``gitpull``.
    kind = models.CharField(max_length=40)
    #: Caller-supplied key that makes repeated requests for the same work
    #: coalesce into one active job.  The unique index below only covers
    #: queued/running rows, so the same key can be used again after it ends.
    idempotency_key = models.CharField(max_length=200)
    #: Task-specific arguments; for gitpull, ebook and target_root.
    payload = models.JSONField(default=dict)

    state = models.CharField(max_length=16, choices=State.choices, default=State.QUEUED)
    attempt = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=3)

    #: Token given to the worker that claimed the job. A report must send it
    #: back, so a stale worker cannot finish a job that was reclaimed.
    claim_token = models.CharField(max_length=64, blank=True)
    #: Host/worker that most recently claimed the job.
    worker = models.CharField(max_length=255, blank=True)
    #: Actor (email or command name) that asked for the job.
    requested_by = models.CharField(max_length=150, blank=True)

    last_error = models.TextField(blank=True)
    result = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("created_at", "id")
        indexes = [
            models.Index(fields=("state", "created_at"), name="jobs_state_created_idx"),
            models.Index(fields=("kind", "state"), name="jobs_kind_state_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=("kind", "idempotency_key"),
                condition=models.Q(state__in=("queued", "running")),
                name="jobs_one_active_per_key",
            )
        ]

    def __str__(self):
        return "%s job %s (%s)" % (self.kind, self.pk, self.state)

    @property
    def ebook(self):
        return self.payload.get("ebook")
