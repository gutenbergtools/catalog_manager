#!/usr/bin/env python3
"""Example worker for the Catalog Manager job queue API.

This file is an example. It is not part of the Django app. Run it on the system
that has gitpull.py and the checkout directories.

It claims a job, runs gitpull.py, and reports success or failure. Use
--enqueue to add a job instead of working.
"""

import argparse
import json
import os
import shlex
import socket
import subprocess
import sys
import time
import urllib.request


def call(url, token, payload=None):
    data = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Authorization": "Bearer %s" % token, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8") or "null")


def claim(base, token, worker, kind):
    return call("%s/api/jobs/claim/" % base, token, {"worker": worker, "kind": kind}).get("job")


def report(base, token, job_id, action, payload):
    return call("%s/api/jobs/%s/%s/" % (base, job_id, action), token, payload)


def run_gitpull(command, ebook, target_root):
    args = shlex.split(command) + [str(ebook), target_root]
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip())
    return (result.stdout or "").strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default=os.environ.get("JOBQUEUE_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--token", default=os.environ.get("JOBQUEUE_API_TOKEN", ""))
    parser.add_argument("--worker", default=os.environ.get("JOBQUEUE_WORKER_NAME", socket.gethostname()))
    parser.add_argument("--command", default=os.environ.get("GITPULL_COMMAND", "python3 gitpull.py"))
    parser.add_argument("--kind", default="gitpull")
    parser.add_argument("--enqueue", type=int, metavar="EBOOK", help="add a job and exit")
    parser.add_argument("--target-root", default="")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--sleep", type=int, default=5)
    args = parser.parse_args()

    if not args.token:
        sys.exit("Set JOBQUEUE_API_TOKEN or pass --token.")

    base = args.api_url.rstrip("/")
    if args.enqueue:
        if not args.target_root:
            sys.exit("Pass --target-root with --enqueue.")
        job = call(
            "%s/api/jobs/" % base,
            args.token,
            {"kind": args.kind, "payload": {"ebook": args.enqueue, "target_root": args.target_root}},
        )
        print(json.dumps(job, indent=2))
        return

    while True:
        job = claim(base, args.token, args.worker, args.kind)
        if job is None:
            print("No job.")
            if args.once:
                return
            time.sleep(args.sleep)
            continue

        try:
            output = run_gitpull(
                args.command,
                job["payload"]["ebook"],
                job["payload"]["target_root"],
            )
        except Exception as exc:
            report(base, args.token, job["id"], "fail", {"error": str(exc)})
            print("Job %s failed: %s" % (job["id"], exc))
        else:
            report(base, args.token, job["id"], "complete", {"result": output})
            print("Job %s completed." % job["id"])

        if args.once:
            return


if __name__ == "__main__":
    main()
