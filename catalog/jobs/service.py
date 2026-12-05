"""Job queue operations.

The API is the queue. A producer adds a job. A worker on another system claims
it, runs the work on its own host, and reports the result. Every transition is
a conditional UPDATE. A running job older than the lease can be claimed again.
"""

import hashlib
import json
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .models import Job

ACTIVE_STATES = (Job.State.QUEUED, Job.State.RUNNING)


def _key(kind, payload):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return "%s:%s" % (kind, hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16])


def enqueue_job(kind, payload, *, idempotency_key=None, requested_by="", max_attempts=3):
    """Insert a job, or return the active job with the same key."""
    idempotency_key = idempotency_key or _key(kind, payload)
    max_attempts = max(1, min(int(max_attempts), settings.JOBQUEUE_MAX_ATTEMPTS))
    with transaction.atomic():
        try:
            with transaction.atomic():
                job = Job.objects.create(
                    kind=kind,
                    idempotency_key=idempotency_key,
                    payload=payload,
                    max_attempts=max_attempts,
                    requested_by=(requested_by or "")[:150],
                )
        except IntegrityError:
            job = (
                Job.objects.select_for_update()
                .filter(kind=kind, idempotency_key=idempotency_key, state__in=ACTIVE_STATES)
                .first()
            )
            if job is None:
                raise
            return job, False
        return job, True


def claim_job(worker="", kind=None):
    """Give the next queued job to one worker and lease it."""
    now = timezone.now()
    cutoff = now - timedelta(seconds=settings.JOBQUEUE_LEASE_SECONDS)
    with transaction.atomic():
        jobs = Job.objects.select_for_update(skip_locked=True).filter(
            Q(state=Job.State.QUEUED) | Q(state=Job.State.RUNNING, started_at__lt=cutoff)
        )
        if kind:
            jobs = jobs.filter(kind=kind)
        job = jobs.order_by("created_at", "id").first()
        if job is None:
            return None
        job.state = Job.State.RUNNING
        job.attempt += 1
        job.worker = str(worker or "")[:255]
        job.started_at = now
        job.finished_at = None
        job.last_error = ""
        job.save()
        return job


def complete_job(job_id, result=""):
    """Mark a claimed job succeeded. Safe to repeat after success."""
    job = Job.objects.filter(pk=job_id).first()
    if job is None:
        return None
    if job.state == Job.State.SUCCEEDED:
        return job
    now = timezone.now()
    updated = Job.objects.filter(pk=job_id, state=Job.State.RUNNING).update(
        state=Job.State.SUCCEEDED,
        result=(result or "")[:8000],
        last_error="",
        finished_at=now,
        updated_at=now,
    )
    return Job.objects.get(pk=job_id) if updated else None


def fail_job(job_id, error=""):
    """Return a claimed job to the queue, or fail it when attempts run out."""
    with transaction.atomic():
        job = Job.objects.select_for_update().filter(pk=job_id).first()
        if job is None:
            return None
        if job.state != Job.State.RUNNING:
            return job
        job.last_error = str(error)[:8000]
        if job.attempt >= job.max_attempts:
            job.state = Job.State.FAILED
            job.finished_at = timezone.now()
        else:
            job.state = Job.State.QUEUED
            job.finished_at = None
        job.save()
        return job
