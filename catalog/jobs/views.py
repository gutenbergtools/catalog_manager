"""JSON API for the job queue.

Producers add jobs. Workers on other systems claim a job, run gitpull on their
own host, and report the result. The Django app never runs gitpull.
"""

import hmac
import json
from functools import wraps

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import Job
from .service import claim_job, complete_job, enqueue_job, fail_job


def _error(message, status, headers=None):
    response = JsonResponse({"error": message}, status=status)
    for key, value in (headers or {}).items():
        response[key] = value
    return response


def _auth(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        expected = settings.JOBQUEUE_API_TOKEN
        if not expected:
            return _error("Job queue API is not configured.", 503)
        authorization = request.headers.get("Authorization", "")
        supplied = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
        if not supplied or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
            return _error("Unauthorized.", 401, {"WWW-Authenticate": "Bearer"})
        return view(request, *args, **kwargs)

    return wrapped


def _body(request):
    try:
        value = json.loads(request.body.decode("utf-8")) if request.body else {}
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid JSON.") from exc
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object.")
    return value


def _job(job):
    return {
        "id": job.pk,
        "kind": job.kind,
        "state": job.state,
        "payload": job.payload,
        "attempt": job.attempt,
        "max_attempts": job.max_attempts,
        "worker": job.worker,
        "last_error": job.last_error,
    }


@csrf_exempt
@_auth
@require_http_methods(["GET", "POST"])
def jobs(request):
    if request.method == "GET":
        return _list(request)
    try:
        body = _body(request)
        kind = body.get("kind")
        payload = body.get("payload")
        requested_by = body.get("requested_by", "api")
        max_attempts = int(body.get("max_attempts", settings.JOBQUEUE_MAX_ATTEMPTS))
        idempotency_key = body.get("idempotency_key")
        if not isinstance(kind, str) or not kind:
            raise ValueError
        if not isinstance(payload, dict):
            raise ValueError
        if not isinstance(requested_by, str) or max_attempts <= 0:
            raise ValueError
        if idempotency_key is not None and not isinstance(idempotency_key, str):
            raise ValueError
    except (TypeError, ValueError):
        return _error("Invalid job request.", 400)

    job, created = enqueue_job(
        kind,
        payload,
        idempotency_key=idempotency_key,
        requested_by=requested_by,
        max_attempts=max_attempts,
    )
    return JsonResponse(_job(job), status=201 if created else 200)


def _list(request):
    try:
        limit = min(max(int(request.GET.get("limit", 50)), 1), 200)
        job_id = int(request.GET["id"]) if "id" in request.GET else None
    except ValueError:
        return _error("Invalid id or limit.", 400)
    state = request.GET.get("state")
    if state and state not in Job.State.values:
        return _error("Unknown state.", 400)

    rows = Job.objects.all()
    if state:
        rows = rows.filter(state=state)
    if job_id is not None:
        rows = rows.filter(pk=job_id)
    rows = list(rows[:limit])
    return JsonResponse({"jobs": [_job(job) for job in rows], "count": len(rows)})


@csrf_exempt
@_auth
@require_http_methods(["POST"])
def job_action(request, action, pk=None):
    try:
        body = _body(request)
    except ValueError as exc:
        return _error(str(exc), 400)

    if action == "claim":
        kind = body.get("kind")
        if kind is not None and not isinstance(kind, str):
            return _error("Invalid kind.", 400)
        job = claim_job(body.get("worker", ""), kind)
        if job is None:
            return JsonResponse({"job": None})
        return JsonResponse({"job": _job(job)})

    if action == "complete":
        job = complete_job(pk, str(body.get("result", "")))
    else:
        job = fail_job(pk, str(body.get("error", "")))
    if job is None:
        return _error("Job is not running.", 409)
    return JsonResponse(_job(job))
