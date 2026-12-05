#!/usr/bin/env python3
"""gitpull worker for the Catalog Manager job queue.

Run this on the system that has gitpull.py and the checkout directories.
It connects to Postgres, waits for gitpull jobs, and runs them one at a time.

    pip install procrastinate
    export JOBQUEUE_DATABASE_URL="postgresql://user:password@127.0.0.1:5432/gutenberg"
    export GITPULL_COMMAND="python3 /path/to/gitpull.py"
    python gitpull_worker.py

The queue tables live in the same schema as Catalog Manager's own tables. Set
DB_SCHEMA too if Catalog Manager does not use the default, "django".
"""

import logging
import os
import shlex
import subprocess

import procrastinate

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


# retry=1: a job that fails is tried one more time, then marked failed.
@app.task(name="gitpull", queue="gitpull", retry=1)
def gitpull(ebook, target_root):
    """Run gitpull.py for one ebook."""
    command = shlex.split(os.environ.get("GITPULL_COMMAND", "python3 gitpull.py"))
    subprocess.run(command + [str(ebook), target_root], check=True)


# A worker that is killed outright leaves its job "doing". This puts such jobs
# back in the queue. It runs every ten minutes.
@app.periodic(cron="*/10 * * * *")
@app.task(queue="gitpull", queueing_lock="retry_stalled_jobs")
async def retry_stalled_jobs(timestamp):
    for job in await app.job_manager.get_stalled_jobs(queue="gitpull"):
        await app.job_manager.retry_job(job)


app.run_worker(queues=["gitpull"])
