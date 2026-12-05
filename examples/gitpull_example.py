#!/usr/bin/env python3
"""Example worker for the Catalog Manager job queue API.

Run this on the system that has gitpull.py and the checkout directories.

Add a job:

    python gitpull_example.py --enqueue 12345 --target-root /var/lib/pg/gitpull

Pull and run one pass:

    python gitpull_example.py --single-run

Process all ready jobs and exit:

    python gitpull_example.py --drain

Keep polling and retry failed jobs:

    python gitpull_example.py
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


def post(url, token, payload):
    """Send JSON to the API and return the JSON response."""
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def enqueue_job(base_url, token, ebook, target_root):
    """Add a gitpull job to the queue."""
    return post(
        f"{base_url}/api/jobs/",
        token,
        {
            "kind": "gitpull",
            "payload": {"ebook": ebook, "target_root": target_root},
        },
    )


def claim_job(base_url, token, worker):
    """Pull the next gitpull job from the queue."""
    response = post(
        f"{base_url}/api/jobs/claim/",
        token,
        {"worker": worker, "kind": "gitpull"},
    )
    return response["job"]


def run_gitpull(command, ebook, target_root):
    """Run gitpull.py for one ebook."""
    args = shlex.split(command, posix=os.name != "nt") + [str(ebook), target_root]
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip())
    return (result.stdout or "").strip()


def report_success(base_url, token, job_id, result):
    return post(f"{base_url}/api/jobs/{job_id}/complete/", token, {"result": result})


def report_failure(base_url, token, job_id, error):
    return post(f"{base_url}/api/jobs/{job_id}/fail/", token, {"error": error})


def work_once(base_url, token, worker, command):
    """Claim one job, run gitpull, and report the result.

    A failure puts the job back in the queue. The next pass claims it again.
    """
    job = claim_job(base_url, token, worker)
    if job is None:
        print("No jobs.")
        return False

    job_id = job["id"]
    attempt = job["attempt"]
    ebook = job["payload"]["ebook"]
    target_root = job["payload"]["target_root"]

    try:
        output = run_gitpull(command, ebook, target_root)
    except Exception as error:
        result = report_failure(base_url, token, job_id, str(error))
        print(f"Job {job_id} failed on attempt {attempt}: {error}")
        print(f"Job {job_id} is {result['state']}.")
    else:
        report_success(base_url, token, job_id, output)
        print(f"Job {job_id} completed on attempt {attempt}.")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default=os.environ.get("JOBQUEUE_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--token", default=os.environ.get("JOBQUEUE_API_TOKEN", ""))
    parser.add_argument("--worker", default=socket.gethostname())
    parser.add_argument("--command", default=os.environ.get("GITPULL_COMMAND", "python3 gitpull.py"))
    parser.add_argument("--enqueue", type=int, metavar="EBOOK", help="add a job and exit")
    parser.add_argument("--target-root", default="")
    parser.add_argument("--single-run", action="store_true", help="run one pass and exit")
    parser.add_argument("--drain", action="store_true", help="run until the queue is empty, then exit")
    parser.add_argument("--sleep", type=int, default=5)
    args = parser.parse_args()

    if not args.token:
        sys.exit("Set JOBQUEUE_API_TOKEN or pass --token.")

    base_url = args.api_url.rstrip("/")

    if args.enqueue:
        if not args.target_root:
            sys.exit("Pass --target-root with --enqueue.")
        job = enqueue_job(base_url, args.token, args.enqueue, args.target_root)
        print(json.dumps(job, indent=2))
        return

    # A failed job is queued again, so the next pass retries it.
    while True:
        worked = work_once(base_url, args.token, args.worker, args.command)
        if args.single_run or (args.drain and not worked):
            return
        time.sleep(args.sleep)


if __name__ == "__main__":
    main()
