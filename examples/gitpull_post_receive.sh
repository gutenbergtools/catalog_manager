#!/bin/sh
# Queue a gitpull job whenever a book's main branch changes.
#
# Install this as "hooks/post-receive" in a book's repository on the Git
# server and make it executable. Git runs it after every push and gives it one
# line per updated branch on standard input:
#
#   <old commit> <new commit> <branch name>
#
# This file holds the queue token. Keep it readable by the Git server's user
# only. To use it for every book at once instead of one repository at a time,
# point core.hooksPath at its folder for that user.

# The HTTPS address of Catalog Manager and the job queue token.
JOBQUEUE_API_URL="https://catalog.example.org"
JOBQUEUE_API_TOKEN="replace-with-the-job-queue-token"
export JOBQUEUE_API_URL JOBQUEUE_API_TOKEN

# Where gitpull_producer.py from the Catalog Manager repository lives.
PRODUCER="/path/to/gitpull_producer.py"

# A book's repository folder is named after the ebook, for example 12345.git.
ebook=$(basename "$PWD" .git)

while read -r old_commit new_commit branch; do
    # gitpull takes the files from main, so other branches change nothing.
    # A deleted branch has no new commit.
    if [ "$branch" = "refs/heads/main" ] && [ "$new_commit" != 0000000000000000000000000000000000000000 ]; then
        python3 "$PRODUCER" --ebook "$ebook" || echo "Could not queue gitpull for ebook $ebook. Add the job by hand." >&2
    fi
done
