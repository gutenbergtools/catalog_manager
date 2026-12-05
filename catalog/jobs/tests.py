import json
from datetime import timedelta

from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import Job
from .service import enqueue_gitpull

TOKEN = "test-token"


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
        self.assertEqual(self.post("/api/jobs/", {"ebook": 123}, token=None).status_code, 401)
        self.assertEqual(self.post("/api/jobs/", {"ebook": 123}, token="wrong").status_code, 401)

    @override_settings(JOBQUEUE_API_TOKEN="")
    def test_disabled_without_token(self):
        self.assertEqual(self.post("/api/jobs/", {"ebook": 123}).status_code, 503)

    def test_enqueue_and_read(self):
        response = self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/pg"})
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["state"], "queued")
        self.assertEqual(data["ebook"], 123)

        status = self.get("/api/jobs/?id=%s" % data["id"])
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["jobs"][0]["id"], data["id"])

        listing = self.get("/api/jobs/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["count"], 1)

    def test_idempotent_active_job(self):
        first = self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/pg"})
        second = self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/pg"})
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(Job.objects.count(), 1)

    def test_different_targets_are_different_jobs(self):
        self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/one"})
        self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/two"})
        self.assertEqual(Job.objects.count(), 2)

    def test_finished_job_can_be_enqueued_again(self):
        first = self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/pg"}).json()
        Job.objects.filter(pk=first["id"]).update(state=Job.State.SUCCEEDED)
        second = self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/pg"})
        self.assertEqual(second.status_code, 201)
        self.assertNotEqual(first["id"], second.json()["id"])
        self.assertEqual(Job.objects.count(), 2)

    def test_validation(self):
        self.assertEqual(self.post("/api/jobs/", {}).status_code, 400)
        self.assertEqual(self.post("/api/jobs/", {"ebook": 0}).status_code, 400)
        self.assertEqual(self.post("/api/jobs/", {"ebook": "x"}).status_code, 400)
        self.assertEqual(self.post("/api/jobs/", {"ebook": 1, "target_root": ""}).status_code, 400)
        self.assertEqual(self.post("/api/jobs/", {"ebook": 1, "max_attempts": 0}).status_code, 400)
        self.assertEqual(self.get("/api/jobs/?state=nope").status_code, 400)
        self.assertEqual(self.get("/api/jobs/?limit=x").status_code, 400)
        self.assertEqual(self.get("/api/jobs/?id=x").status_code, 400)

    def test_unknown_job_is_an_empty_list(self):
        response = self.get("/api/jobs/?id=999")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 0)

    def test_claim_returns_next_job(self):
        job_id = self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/pg"}).json()["id"]
        response = self.post("/api/jobs/claim/", {"worker": "host-1"})
        self.assertEqual(response.status_code, 200)
        job = response.json()["job"]
        self.assertEqual(job["id"], job_id)
        self.assertEqual(job["state"], "running")
        self.assertEqual(job["attempt"], 1)
        self.assertTrue(job["claim_token"])
        self.assertEqual(Job.objects.get(pk=job_id).worker, "host-1")

    def test_claim_empty(self):
        response = self.post("/api/jobs/claim/", {"worker": "host-1"})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["job"])

    def test_complete(self):
        job_id = self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/pg"}).json()["id"]
        token = self.post("/api/jobs/claim/", {"worker": "host-1"}).json()["job"]["claim_token"]
        response = self.post(
            "/api/jobs/%s/complete/" % job_id,
            {"claim_token": token, "result": "pulled"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "succeeded")

        repeat = self.post("/api/jobs/%s/complete/" % job_id, {"claim_token": token})
        self.assertEqual(repeat.status_code, 200)
        self.assertEqual(repeat.json()["state"], "succeeded")

    def test_complete_rejects_wrong_token(self):
        job_id = self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/pg"}).json()["id"]
        self.post("/api/jobs/claim/", {"worker": "host-1"})
        response = self.post("/api/jobs/%s/complete/" % job_id, {"claim_token": "wrong"})
        self.assertEqual(response.status_code, 409)

    def test_fail_requeues_then_fails(self):
        job_id = self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/pg", "max_attempts": 2}).json()["id"]
        token = self.post("/api/jobs/claim/", {"worker": "host-1"}).json()["job"]["claim_token"]
        response = self.post("/api/jobs/%s/fail/" % job_id, {"claim_token": token, "error": "boom"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "queued")

        token = self.post("/api/jobs/claim/", {"worker": "host-1"}).json()["job"]["claim_token"]
        response = self.post("/api/jobs/%s/fail/" % job_id, {"claim_token": token, "error": "boom"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "failed")

    def test_fail_rejects_wrong_token(self):
        job_id = self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/pg"}).json()["id"]
        self.post("/api/jobs/claim/", {"worker": "host-1"})
        response = self.post("/api/jobs/%s/fail/" % job_id, {"claim_token": "wrong"})
        self.assertEqual(response.status_code, 409)

    def test_claim_does_not_reclaim_before_lease(self):
        self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/pg"})
        first = self.post("/api/jobs/claim/", {"worker": "host-1"}).json()["job"]
        second = self.post("/api/jobs/claim/", {"worker": "host-2"})
        self.assertIsNone(second.json()["job"])
        self.assertEqual(Job.objects.get(pk=first["id"]).state, "running")

    @override_settings(JOBQUEUE_LEASE_SECONDS=3600)
    def test_claim_reclaims_stale_running_job(self):
        job_id = self.post("/api/jobs/", {"ebook": 123, "target_root": "/tmp/pg"}).json()["id"]
        first = self.post("/api/jobs/claim/", {"worker": "host-1"}).json()["job"]
        Job.objects.filter(pk=job_id).update(started_at=timezone.now() - timedelta(seconds=7200))

        response = self.post("/api/jobs/claim/", {"worker": "host-2"})
        job = response.json()["job"]
        self.assertEqual(job["id"], job_id)
        self.assertEqual(job["attempt"], 2)
        self.assertNotEqual(job["claim_token"], first["claim_token"])


class EnqueueTests(TestCase):
    def test_deduplicates_active_jobs(self):
        first, created = enqueue_gitpull(123, "/tmp/pg")
        second, created_again = enqueue_gitpull(123, "/tmp/pg")
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Job.objects.count(), 1)

    def test_rejects_bad_ebook(self):
        self.assertRaises(ValueError, enqueue_gitpull, 0, "/tmp/pg")


class JobModelTests(TestCase):
    def test_only_one_active_job_per_key(self):
        Job.objects.create(kind="gitpull", idempotency_key="k", payload={})
        with self.assertRaises(IntegrityError):
            Job.objects.create(kind="gitpull", idempotency_key="k", payload={})

    def test_finished_job_does_not_block_key(self):
        Job.objects.create(kind="gitpull", idempotency_key="k", payload={}, state=Job.State.SUCCEEDED)
        Job.objects.create(kind="gitpull", idempotency_key="k", payload={})
        self.assertEqual(Job.objects.filter(idempotency_key="k").count(), 2)
