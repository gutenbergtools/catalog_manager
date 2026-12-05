#!/usr/bin/env python3
"""Add a gitpull job to the Catalog Manager job queue.

Run this on any system that can reach Catalog Manager over HTTPS.

    export JOBQUEUE_API_URL="https://catalog.example.org"
    export JOBQUEUE_API_TOKEN="<token>"
    python gitpull_producer.py --ebook 12345 --target-root /var/lib/pg/gitpull

`--target-root` is the checkout directory on the worker, not on this system.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def add_job(api_url, token, ebook, target_root):
    """Send one gitpull job. Return the job id."""
    request = urllib.request.Request(
        f"{api_url}/api/jobs/",
        data=json.dumps({"kind": "gitpull", "payload": {"ebook": ebook, "target_root": target_root}}).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))["id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default=os.environ.get("JOBQUEUE_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--token", default=os.environ.get("JOBQUEUE_API_TOKEN", ""))
    parser.add_argument("--ebook", type=int, required=True, help="ebook number to pull")
    parser.add_argument("--target-root", required=True, help="checkout directory on the worker")
    args = parser.parse_args()

    if not args.token:
        sys.exit("Set JOBQUEUE_API_TOKEN or pass --token.")
    try:
        job_id = add_job(args.api_url.rstrip("/"), args.token, args.ebook, args.target_root)
    except urllib.error.HTTPError as error:
        sys.exit(f"Catalog Manager rejected the job. HTTP {error.code}: {error.read().decode('utf-8')}")
    print(f"Added gitpull job {job_id} for ebook {args.ebook}.")


if __name__ == "__main__":
    main()
