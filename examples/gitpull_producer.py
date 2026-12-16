#!/usr/bin/env python3
"""Add a gitpull job to the Catalog Manager job queue.

Run this on any system that can reach Catalog Manager over HTTPS, once for
each ebook to pull.

    export JOBQUEUE_API_URL="https://catalog.example.org"
    export JOBQUEUE_API_TOKEN="<token>"
    python gitpull_producer.py --ebook 12345

The job carries only the ebook number. The worker works out where the files
go on ibiblio.

If the Workflow has written <ebook number>.json for this ebook in PUSHDIR, the
folder the Workflow writes to, the job also carries the contents of that file
as metadata, which a new book needs, and the email addresses in its NOTIFY
field, who get an email with the result. If there is only a <ebook number>.txt
file, the job instead names the user who owns it.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import pwd
except ImportError:  # Windows has no user database
    pwd = None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so the bearer token is never forwarded elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def trigger_file(push_dir, ebook):
    """Return the Workflow's JSON file for this ebook, or its txt file, or None."""
    for extension in (".json", ".txt"):
        path = Path(push_dir, f"{ebook}{extension}")
        if path.is_file():
            return path
    return None


def add_job(api_url, token, payload):
    """Send one gitpull job. Return the job id."""
    request = urllib.request.Request(
        f"{api_url}/api/jobs/",
        data=json.dumps({"kind": "gitpull", "payload": payload}).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    # Do not follow redirects: urllib copies Authorization to the new target.
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))["id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default=os.environ.get("JOBQUEUE_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--token", default=os.environ.get("JOBQUEUE_API_TOKEN", ""))
    parser.add_argument("--ebook", type=int, required=True, help="ebook number to pull")
    parser.add_argument(
        "--push-dir",
        default=os.environ.get("PUSHDIR", "/home/push"),
        help="folder the Workflow writes trigger files to",
    )
    args = parser.parse_args()

    if not args.token:
        sys.exit("Set JOBQUEUE_API_TOKEN or pass --token.")
    parsed_url = urllib.parse.urlparse(args.api_url)
    if parsed_url.scheme != "https" and parsed_url.hostname not in ("127.0.0.1", "::1", "localhost"):
        sys.exit("Refusing to send the job token over plain HTTP. Use https:// or a loopback address.")
    payload = {"ebook": args.ebook}
    trigger = trigger_file(args.push_dir, args.ebook)
    if trigger is not None:
        if trigger.suffix == ".json":
            for attempt in (1, 2):
                try:
                    payload["metadata"] = json.loads(trigger.read_text(encoding="utf-8"))
                    break
                except ValueError:
                    # The Workflow may still be writing the file.
                    if attempt == 2:
                        sys.exit(f"{trigger} is not valid JSON.")
                    time.sleep(1)
            # Whoever submitted the book listed the addresses to email.
            metadata = payload["metadata"]
            data = metadata.get("DATA") if isinstance(metadata, dict) else None
            notify = (data or {}).get("NOTIFY") if isinstance(data, dict) else None
            if isinstance(notify, str):
                notify = [address.strip() for address in notify.split(",")]
            if notify:
                payload["notify"] = notify
        if pwd is not None and "notify" not in payload:
            # An update has no metadata. dopull.py emailed the user who owns the trigger file.
            uid = trigger.stat().st_uid
            try:
                payload["notify"] = pwd.getpwuid(uid).pw_name
            except KeyError:
                payload["notify"] = str(uid)

    try:
        job_id = add_job(args.api_url.rstrip("/"), args.token, payload)
    except urllib.error.HTTPError as error:
        sys.exit(f"Catalog Manager rejected the job. HTTP {error.code}: {error.read().decode('utf-8')}")
    except (urllib.error.URLError, TimeoutError) as error:
        sys.exit(f"Could not reach Catalog Manager at {args.api_url}: {error}")
    print(f"Added gitpull job {job_id} for ebook {args.ebook}.")
    if "metadata" in payload:
        print("It includes the book's metadata.")


if __name__ == "__main__":
    main()
