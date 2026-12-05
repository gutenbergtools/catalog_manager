#!/usr/bin/env python3
"""Add a gitpull job to the Catalog Manager job queue.

Run this on any system that can reach Catalog Manager over HTTPS, once for
each ebook to pull.

    export JOBQUEUE_API_URL="https://catalog.example.org"
    export JOBQUEUE_API_TOKEN="<token>"
    python gitpull_producer.py --ebook 12345

The job carries only the ebook number. The worker works out where the files
go on ibiblio.

A new book also needs its catalog metadata. That is the JSON file the
Workflow writes for the book. The producer looks for <ebook number>.json in
PUSHDIR, the folder the Workflow writes to, and sends its contents with the
job.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def read_metadata(push_dir, ebook):
    """Return the contents of the Workflow's JSON file for this ebook, or None."""
    path = Path(push_dir, f"{ebook}.json")
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return None


def add_job(api_url, token, ebook, metadata=None):
    """Send one gitpull job. Return the job id."""
    payload = {"ebook": ebook}
    if metadata is not None:
        payload["metadata"] = metadata
    request = urllib.request.Request(
        f"{api_url}/api/jobs/",
        data=json.dumps({"kind": "gitpull", "payload": payload}).encode("utf-8"),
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
    parser.add_argument(
        "--push-dir", default=os.environ.get("PUSHDIR", "/home/push"), help="folder the Workflow writes JSON files to"
    )
    args = parser.parse_args()

    if not args.token:
        sys.exit("Set JOBQUEUE_API_TOKEN or pass --token.")
    metadata = None
    if args.push_dir:
        try:
            metadata = read_metadata(args.push_dir, args.ebook)
        except ValueError:
            sys.exit(f"The metadata file for ebook {args.ebook} in {args.push_dir} is not valid JSON.")
    try:
        job_id = add_job(args.api_url.rstrip("/"), args.token, args.ebook, metadata)
    except urllib.error.HTTPError as error:
        sys.exit(f"Catalog Manager rejected the job. HTTP {error.code}: {error.read().decode('utf-8')}")
    print(f"Added gitpull job {job_id} for ebook {args.ebook}.")
    if metadata is not None:
        print("It includes the book's metadata.")


if __name__ == "__main__":
    main()
