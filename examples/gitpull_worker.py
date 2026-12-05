#!/usr/bin/env python3
"""gitpull worker for the Catalog Manager job queue.

Run this on ibiblio, in the folder that has gitpull.py. It takes the place of
the cron job that ran puller.py: it waits for gitpull jobs and runs them one
at a time.

    pip install procrastinate
    export JOBQUEUE_DATABASE_URL="postgresql://user:password@127.0.0.1:5432/gutenberg"
    python gitpull_worker.py

PUBLIC, PRIVATE and UPSTREAM_REPO_DIR mean what they mean in puller.py.

The queue tables live in the same schema as Catalog Manager's own tables. Set
DB_SCHEMA too if Catalog Manager does not use the default, "django".
"""

import json
import logging
import os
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


# retry=1: a job that fails is tried one more time, then marked failed.
@app.task(name="gitpull", queue="gitpull", retry=1)
def gitpull(ebook, metadata=None):
    """Pull the latest files for one ebook, then ask for a catalog update."""
    origin = f"{UPSTREAM_REPO_DIR}{ebook}.git/"
    target = os.path.join(PUBLIC, "files", str(ebook))
    os.makedirs(target, exist_ok=True)
    if not update_folder(origin, target):
        raise RuntimeError(f"gitpull failed for ebook {ebook}")

    if metadata is not None:
        # A new book's catalog record, the contents of the Workflow's JSON
        # file. fileinfo.py reads it from here.
        Path(PRIVATE, "logs", "json", f"{ebook}.json").write_text(json.dumps(metadata), encoding="utf-8")

    # The dopush stage indexes the ebook when it finds this file. puller.py
    # moved a trigger file there. Here the job itself is the trigger.
    Path(os.path.join(PRIVATE, "logs", "dopush", f"{ebook}.zip.trig")).touch()


# A worker that is killed outright leaves its job "doing". This puts such jobs
# back in the queue. It runs every ten minutes.
@app.periodic(cron="*/10 * * * *")
@app.task(queue="gitpull", queueing_lock="retry_stalled_jobs")
async def retry_stalled_jobs(timestamp):
    for job in await app.job_manager.get_stalled_jobs(queue="gitpull"):
        await app.job_manager.retry_job(job)


app.run_worker(queues=["gitpull"])
