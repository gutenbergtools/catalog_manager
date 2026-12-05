"""Job queue API.

A producer adds a job over HTTPS. Procrastinate stores it in Postgres, and a
worker that connects to the same database runs it. The Django app never runs
gitpull.
"""

import hmac
import json
from functools import wraps

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from procrastinate.contrib.django import app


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


@csrf_exempt
@_auth
@require_http_methods(["POST"])
def jobs(request):
    """Add a job. The body is {"kind": "...", "payload": {...}}."""
    try:
        body = _body(request)
        kind = body["kind"]
        payload = body.get("payload", {})
        if not isinstance(kind, str) or not kind or len(kind) > 128 or not isinstance(payload, dict):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return _error('Send {"kind": "gitpull", "payload": {...}}.', 400)

    # The kind is both the task name and its queue. A worker listens on the
    # queues it knows how to run, so it only takes those kinds.
    job_id = app.configure_task(kind, queue=kind).defer(**payload)
    return JsonResponse({"id": job_id, "kind": kind, "payload": payload}, status=201)
