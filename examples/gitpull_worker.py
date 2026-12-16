#!/usr/bin/env python3
"""gitpull worker for the Catalog Manager job queue.

Run this on ibiblio, in the folder that has gitpull.py. It takes the place of
the cron job that ran puller.py: it waits for gitpull jobs and runs them one
at a time.

    export JOBQUEUE_DATABASE_URL="postgresql://user:password@127.0.0.1:5432/gutenberg"
    uv run --with procrastinate python gitpull_worker.py

PUBLIC, PRIVATE and UPSTREAM_REPO_DIR mean what they mean in puller.py.
EMAIL_FROM is the address that result emails come from. It defaults to
gitpull@ followed by this machine's name.

The queue tables live in the same schema as Catalog Manager's own tables. Set
DB_SCHEMA too if Catalog Manager does not use the default, "django".
"""

import json
import logging
import os
import smtplib
import socket
from email.message import EmailMessage
from email.utils import parseaddr
from pathlib import Path

import procrastinate
from gitpull import update_folder

# Log each job as it starts and ends.
logging.basicConfig(level=logging.INFO)
# Procrastinate warns when its app is defined in the script that runs it.
# That is fine here, so silence that warning.
logging.getLogger("procrastinate.blueprints").setLevel(logging.ERROR)

app = procrastinate.App(
    connector=procrastinate.PsycopgConnector(
        conninfo=os.environ["JOBQUEUE_DATABASE_URL"],
        kwargs={"options": "-csearch_path=" + os.environ.get("DB_SCHEMA", "django")},
    )
)

PUBLIC = os.getenv("PUBLIC") or ""
PRIVATE = os.getenv("PRIVATE") or ""
UPSTREAM_REPO_DIR = os.getenv("UPSTREAM_REPO_DIR") or "https://github.com/gutenbergbooks/"
EMAIL_FROM = os.getenv("EMAIL_FROM") or f"gitpull@{socket.getfqdn()}"
# How many times a job that fails is tried again.
RETRIES = 1


def send_email(recipient, subject, body):
    """Send one email through the local mail server. A failed send is only logged."""
    message = EmailMessage()
    message["From"] = EMAIL_FROM
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)
    try:
        with smtplib.SMTP("localhost", timeout=30) as server:
            server.send_message(message)
    except OSError as error:
        logging.getLogger(__name__).warning("Could not email %s: %s", recipient, error)


def _ebook_number(value):
    """The ebook as a positive int: it becomes part of filesystem paths."""
    try:
        ebook = int(value)
    except (TypeError, ValueError):
        raise ValueError("Invalid ebook number.") from None
    if ebook < 1:
        raise ValueError("Invalid ebook number.")
    return ebook


def _under(base, *parts):
    """A path inside base, refusing anything that resolves outside it."""
    root = Path(base).resolve()
    path = root.joinpath(*parts).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Path escapes its directory.")
    return path


def _recipients(notify):
    """Validated email addresses from the job payload, dropping anything odd."""
    values = [notify] if isinstance(notify, str) else list(notify or [])
    found = []
    for value in values:
        if not isinstance(value, str) or "\r" in value or "\n" in value:
            continue
        address = parseaddr(value)[1]
        if address and "@" in address and address not in found:
            found.append(address)
    return ", ".join(found)


def pull(ebook, metadata):
    """Pull an ebook's files, save its metadata if it is a new book, and start the catalog update."""
    if not PUBLIC or not PRIVATE:
        raise RuntimeError("Set PUBLIC and PRIVATE to the ibiblio folders.")
    ebook = _ebook_number(ebook)
    origin = f"{UPSTREAM_REPO_DIR}{ebook}.git/"
    target = _under(PUBLIC, "files", str(ebook))
    target.mkdir(parents=True, exist_ok=True)
    if not update_folder(origin, str(target)):
        raise RuntimeError(f"gitpull failed for ebook {ebook}")

    if metadata is not None:
        # A new book's catalog record, the contents of the Workflow's JSON
        # file. fileinfo.py reads it from here. Write it atomically: a crash
        # mid-write must not leave truncated JSON behind.
        json_path = _under(PRIVATE, "logs", "json", f"{ebook}.json")
        json_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = json_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(metadata), encoding="utf-8")
        os.replace(tmp, json_path)

    # The dopush stage indexes the ebook when it finds this file. puller.py
    # moved a trigger file there. Here the job itself is the trigger.
    trigger = _under(PRIVATE, "logs", "dopush", f"{ebook}.zip.trig")
    trigger.parent.mkdir(parents=True, exist_ok=True)
    trigger.touch()


@app.task(name="gitpull", queue="gitpull", retry=RETRIES, pass_context=True)
def gitpull(context, ebook, metadata=None, notify=None):
    """Pull one ebook, then email the result to notify if the job names someone."""
    recipient = _recipients(notify)
    try:
        pull(ebook, metadata)
    except Exception as error:
        # Earlier attempts are tried again, so only the last one is reported.
        # attempts counts the current run (the first attempt is 1).
        if recipient and context.job.attempts >= RETRIES + 1:
            send_email(recipient, f"Ebook {ebook}: gitpull failed", str(error))
        raise
    if recipient:
        send_email(
            recipient,
            f"Ebook {ebook}: gitpull succeeded",
            "The files were updated. The catalog update was started.",
        )


# A worker that is killed outright leaves its job "doing". This puts such jobs
# back in the queue. It runs every ten minutes.
@app.periodic(cron="*/10 * * * *")
@app.task(queue="gitpull", queueing_lock="retry_stalled_jobs")
async def retry_stalled_jobs(timestamp):
    for job in await app.job_manager.get_stalled_jobs(queue="gitpull"):
        await app.job_manager.retry_job(job)


if __name__ == "__main__":
    app.run_worker(queues=["gitpull"])
