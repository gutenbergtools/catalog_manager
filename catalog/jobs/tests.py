import json
from datetime import timedelta

from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import Job
from .service import enqueue_job

TOKEN = "test-token"


def gitpull(ebook=123, target="/tmp/pg", **extra):
    body = {"kind": "gitpull", "payload": {"ebook": ebook, "target_root": target}}
    body.update(extra)
    return body


@override_settings(JOBQUEUE_API_TOKEN=TOKEN)
class JobApiTests(TestCase):
    def post(self, path, payload=None, token=TOKEN):
        headers = {"HTTP_AUTHORIZATION": "Bearer %s" % token} if token else {}
        return self.client.post(
            path,
            data=json.dumps(payload or {}),
            content_type="application/json",
            **headers,
        )

    def get(self, path, token=TOKEN):
        return self.client.get(path, HTTP_AUTHORIZATION="Bearer %s" % token)

    def test_requires_token(self):
        self.assertEqual(self.post("/api/jobs/", {}, token=None).status_code, 401)
        self.assertEqual(self.post("/api/jobs/", {}, token="wrong").status_code, 401)

    @override_settings(JOBQUEUE_API_TOKEN="")
    def test_disabled_without_token(self):
        self.assertEqual(self.post("/api/jobs/", {}).status_code, 503)

    def test_enqueue_and_read(self):
        response = self.post("/api/jobs/", gitpull())
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["kind"], "gitpull")
        self.assertEqual(data["state"], "queued")
        self.assertEqual(data["payload"]["ebook"], 123)

        status = self.get("/api/jobs/?id=%s" % data["id"])
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["jobs"][0]["id"], data["id"])

        listing = self.get("/api/jobs/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["count"], 1)

    def test_generic_job(self):
        response = self.post("/api/jobs/", {"kind": "metadata", "payload": {"book": 123}})
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["kind"], "metadata")
        self.assertEqual(data["payload"], {"book": 123})
        self.assertEqual(Job.objects.get(pk=data["id"]).payload, {"book": 123})

    def test_idempotent_active_job(self):
        first = self.post("/api/jobs/", gitpull())
        second = self.post("/api/jobs/", gitpull())
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(Job.objects.count(), 1)

    def test_different_targets_are_different_jobs(self):
        self.post("/api/jobs/", gitpull(target="/tmp/one"))
        self.post("/api/jobs/", gitpull(target="/tmp/two"))
        self.assertEqual(Job.objects.count(), 2)

    def test_finished_job_can_be_enqueued_again(self):
        first = self.post("/api/jobs/", gitpull()).json()
        Job.objects.filter(pk=first["id"]).update(state=Job.State.SUCCEEDED)
        second = self.post("/api/jobs/", gitpull())
        self.assertEqual(second.status_code, 201)
        self.assertNotEqual(first["id"], second.json()["id"])
        self.assertEqual(Job.objects.count(), 2)

    def test_validation(self):
        self.assertEqual(self.post("/api/jobs/", {}).status_code, 400)
        self.assertEqual(self.post("/api/jobs/", {"kind": "gitpull"}).status_code, 400)
        self.assertEqual(self.post("/api/jobs/", {"payload": {}}).status_code, 400)
        self.assertEqual(self.post("/api/jobs/", {"kind": "gitpull", "payload": []}).status_code, 400)
        self.assertEqual(self.post("/api/jobs/", gitpull(max_attempts=0)).status_code, 400)
        self.assertEqual(self.post("/api/jobs/", gitpull(idempotency_key=5)).status_code, 400)
        self.assertEqual(self.get("/api/jobs/?state=nope").status_code, 400)
        self.assertEqual(self.get("/api/jobs/?limit=x").status_code, 400)
        self.assertEqual(self.get("/api/jobs/?id=x").status_code, 400)

    def test_unknown_job_is_an_empty_list(self):
        response = self.get("/api/jobs/?id=999")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 0)

    def test_claim_returns_next_job(self):
        job_id = self.post("/api/jobs/", gitpull()).json()["id"]
        response = self.post("/api/jobs/claim/", {"worker": "host-1"})
        self.assertEqual(response.status_code, 200)
        job = response.json()["job"]
        self.assertEqual(job["id"], job_id)
        self.assertEqual(job["state"], "running")
        self.assertEqual(job["attempt"], 1)
        self.assertEqual(job["payload"]["ebook"], 123)
        self.assertEqual(Job.objects.get(pk=job_id).worker, "host-1")

    def test_claim_filters_by_kind(self):
        self.post("/api/jobs/", gitpull(ebook=1))
        self.post("/api/jobs/", {"kind": "metadata", "payload": {"book": 2}})
        response = self.post("/api/jobs/claim/", {"worker": "host-1", "kind": "metadata"})
        job = response.json()["job"]
        self.assertEqual(job["kind"], "metadata")
        self.assertEqual(job["payload"], {"book": 2})

    def test_claim_empty(self):
        response = self.post("/api/jobs/claim/", {"worker": "host-1"})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["job"])

    def test_complete(self):
        job_id = self.post("/api/jobs/", gitpull()).json()["id"]
        self.post("/api/jobs/claim/", {"worker": "host-1"})
        response = self.post("/api/jobs/%s/complete/" % job_id, {"result": "pulled"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "succeeded")

        repeat = self.post("/api/jobs/%s/complete/" % job_id)
        self.assertEqual(repeat.status_code, 200)
        self.assertEqual(repeat.json()["state"], "succeeded")

    def test_complete_rejects_queued_job(self):
        job_id = self.post("/api/jobs/", gitpull()).json()["id"]
        response = self.post("/api/jobs/%s/complete/" % job_id)
        self.assertEqual(response.status_code, 409)

    def test_fail_requeues_then_fails(self):
        job_id = self.post("/api/jobs/", gitpull(max_attempts=2)).json()["id"]
        self.post("/api/jobs/claim/", {"worker": "host-1"})
        response = self.post("/api/jobs/%s/fail/" % job_id, {"error": "boom"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "queued")

        self.post("/api/jobs/claim/", {"worker": "host-1"})
        response = self.post("/api/jobs/%s/fail/" % job_id, {"error": "boom"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "failed")

    def test_fail_rejects_queued_job(self):
        job_id = self.post("/api/jobs/", gitpull()).json()["id"]
        response = self.post("/api/jobs/%s/fail/" % job_id, {"error": "boom"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "queued")

    def test_failed_job_goes_to_back_of_queue(self):
        first_id = self.post("/api/jobs/", gitpull(ebook=1)).json()["id"]
        second_id = self.post("/api/jobs/", gitpull(ebook=2)).json()["id"]

        claimed = self.post("/api/jobs/claim/", {"worker": "host-1"}).json()["job"]
        self.assertEqual(claimed["id"], first_id)
        self.post("/api/jobs/%s/fail/" % first_id, {"error": "boom"})

        next_job = self.post("/api/jobs/claim/", {"worker": "host-1"}).json()["job"]
        self.assertEqual(next_job["id"], second_id)

    def test_claim_does_not_reclaim_before_lease(self):
        self.post("/api/jobs/", gitpull())
        first = self.post("/api/jobs/claim/", {"worker": "host-1"}).json()["job"]
        second = self.post("/api/jobs/claim/", {"worker": "host-2"})
        self.assertIsNone(second.json()["job"])
        self.assertEqual(Job.objects.get(pk=first["id"]).state, "running")

    @override_settings(JOBQUEUE_LEASE_SECONDS=3600)
    def test_claim_reclaims_stale_running_job(self):
        job_id = self.post("/api/jobs/", gitpull()).json()["id"]
        self.post("/api/jobs/claim/", {"worker": "host-1"})
        Job.objects.filter(pk=job_id).update(started_at=timezone.now() - timedelta(seconds=7200))

        response = self.post("/api/jobs/claim/", {"worker": "host-2"})
        job = response.json()["job"]
        self.assertEqual(job["id"], job_id)
        self.assertEqual(job["attempt"], 2)
        self.assertEqual(job["worker"], "host-2")


class EnqueueTests(TestCase):
    def test_deduplicates_active_jobs(self):
        payload = {"ebook": 123, "target_root": "/tmp/pg"}
        first, created = enqueue_job("gitpull", payload)
        second, created_again = enqueue_job("gitpull", payload)
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Job.objects.count(), 1)

    def test_different_kinds_do_not_collide(self):
        enqueue_job("gitpull", {"ebook": 1})
        enqueue_job("metadata", {"ebook": 1})
        self.assertEqual(Job.objects.count(), 2)


class JobModelTests(TestCase):
    def test_only_one_active_job_per_key(self):
        Job.objects.create(kind="gitpull", idempotency_key="k", payload={})
        with self.assertRaises(IntegrityError):
            Job.objects.create(kind="gitpull", idempotency_key="k", payload={})

    def test_finished_job_does_not_block_key(self):
        Job.objects.create(kind="gitpull", idempotency_key="k", payload={}, state=Job.State.SUCCEEDED)
        Job.objects.create(kind="gitpull", idempotency_key="k", payload={})
        self.assertEqual(Job.objects.filter(idempotency_key="k").count(), 2)
