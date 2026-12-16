"""Job queue API.

A producer adds a job over HTTPS. Procrastinate stores it in Postgres, and a
worker that connects to the same database runs it. The Django app never runs
gitpull.
"""

import hmac
import json
import math
from functools import wraps

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit
from procrastinate.contrib.django import app
from procrastinate.exceptions import AlreadyEnqueued

# Kinds a worker in this deployment actually runs.
JOB_KINDS = {"gitpull"}
# Ebook numbers match the catalog's own bound; notify lists stay short.
EBOOK_MAX = 99999999
NOTIFY_MAX = 20
JSON_DEPTH_MAX = 32
# jsonb stores a JSON number as numeric: at most this many digits before the
# decimal point. A longer integer is an error from Postgres, not a value.
JSON_INT_DIGITS = 131072


def _jsonable(value, depth=0):
    """Reject values Postgres jsonb and the worker cannot store."""
    if depth > JSON_DEPTH_MAX:
        raise ValueError("JSON too deep.")
    if isinstance(value, str):
        if "\x00" in value or any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ValueError("Invalid JSON.")
        return
    if isinstance(value, list):
        for item in value:
            _jsonable(item, depth + 1)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("Invalid JSON.")
            _jsonable(key, depth + 1)
            _jsonable(item, depth + 1)
        return
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, int):
        # 1 followed by JSON_INT_DIGITS zeros is one digit over the numeric limit.
        if value != 0 and len(str(abs(value))) > JSON_INT_DIGITS:
            raise ValueError("Invalid JSON.")
        return
    if isinstance(value, float):
        # 1e309 overflows to inf inside json.loads and never calls parse_constant.
        # Postgres jsonb rejects Infinity, so it must not reach the queue.
        if not math.isfinite(value):
            raise ValueError("Invalid JSON.")
        return
    raise ValueError("Invalid JSON.")


def _payload_error(kind, payload):
    """A message describing why a job payload is invalid, or None."""
    if kind == "gitpull":
        unknown = set(payload) - {"ebook", "metadata", "notify"}
        if unknown:
            return "Unknown job field: %s." % ", ".join(sorted(unknown))
        ebook = payload.get("ebook")
        if isinstance(ebook, bool) or not isinstance(ebook, int) or ebook < 1 or ebook > EBOOK_MAX:
            return "The ebook must be a positive whole number."
        if "metadata" in payload and not isinstance(payload["metadata"], dict):
            return "The metadata must be a JSON object."
        notify = payload.get("notify")
        if notify is not None and not (
            isinstance(notify, str)
            or (
                isinstance(notify, list)
                and len(notify) <= NOTIFY_MAX
                and all(isinstance(item, str) for item in notify)
            )
        ):
            return "The notify field must be an address or a list of addresses."
    return None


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


def _no_constant(_name):
    # NaN/Infinity are not valid jsonb and must not reach Procrastinate.
    raise ValueError("Invalid JSON.")


def _body(request):
    try:
        raw = request.body.decode("utf-8") if request.body else "{}"
        value = json.loads(raw, parse_constant=_no_constant)
        _jsonable(value)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise ValueError("Invalid JSON.") from exc
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object.")
    return value


@csrf_exempt
@ratelimit(key="ip", rate=settings.RATE_POST, method="POST", block=True)
@_auth
@require_http_methods(["POST"])
def jobs(request):
    """Add a job. The body is {"kind": "...", "payload": {...}}."""
    try:
        body = _body(request)
        kind = body["kind"]
        payload = body.get("payload", {})
        if not isinstance(kind, str) or kind not in JOB_KINDS or not isinstance(payload, dict):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return _error('Send {"kind": "gitpull", "payload": {"ebook": 123}}.', 400)

    problem = _payload_error(kind, payload)
    if problem:
        return _error(problem, 400)

    # The kind is both the task name and its queue. A worker listens on the
    # queues it knows how to run, so it only takes those kinds.
    # The per-ebook locks keep a retried request from queueing a duplicate and
    # two workers from running the same pull at once.
    ebook = payload.get("ebook")
    key = f"{kind}:{ebook}" if ebook is not None else None
    try:
        job_id = app.configure_task(kind, queue=kind, queueing_lock=key, lock=key).defer(**payload)
    except AlreadyEnqueued:
        return _error("That job is already queued or running.", 409)
    return JsonResponse({"id": job_id, "kind": kind, "payload": payload}, status=201)
