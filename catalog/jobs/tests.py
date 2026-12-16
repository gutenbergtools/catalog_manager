import json
from unittest import mock

from django.test import TestCase, override_settings

TOKEN = "test-token"


def gitpull():
    return {"kind": "gitpull", "payload": {"ebook": 123}}


@override_settings(JOBQUEUE_API_TOKEN=TOKEN)
class JobApiTests(TestCase):
    def post(self, payload, token=TOKEN, raw=False):
        headers = {"HTTP_AUTHORIZATION": "Bearer %s" % token} if token else {}
        data = payload if raw else json.dumps(payload)
        return self.client.post("/api/jobs/", data=data, content_type="application/json", **headers)

    @mock.patch("catalog.jobs.views.app")
    def test_adds_job(self, app):
        app.configure_task.return_value.defer.return_value = 7

        response = self.post(gitpull())

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json(), {"id": 7, "kind": "gitpull", "payload": {"ebook": 123}})
        # The kind is both the task name and its queue; the per-ebook locks
        # stop duplicate queueing and concurrent runs.
        app.configure_task.assert_called_once_with(
            "gitpull", queue="gitpull", queueing_lock="gitpull:123", lock="gitpull:123"
        )
        app.configure_task.return_value.defer.assert_called_once_with(ebook=123)

    @mock.patch("catalog.jobs.views.app")
    def test_rejects_unknown_kind(self, app):
        response = self.post({"kind": "cleanup"})

        self.assertEqual(response.status_code, 400)
        app.configure_task.assert_not_called()

    @mock.patch("catalog.jobs.views.app")
    def test_duplicate_job_is_a_conflict(self, app):
        from procrastinate.exceptions import AlreadyEnqueued

        app.configure_task.return_value.defer.side_effect = AlreadyEnqueued

        self.assertEqual(self.post(gitpull()).status_code, 409)

    @mock.patch("catalog.jobs.views.app")
    def test_passes_nested_payload_unchanged(self, app):
        app.configure_task.return_value.defer.return_value = 9
        metadata = {"DATA": {"TITLE": "Birds", "NOTIFY": ["reader@example.org"]}}

        response = self.post({"kind": "gitpull", "payload": {"ebook": 5, "metadata": metadata}})

        self.assertEqual(response.status_code, 201)
        app.configure_task.return_value.defer.assert_called_once_with(ebook=5, metadata=metadata)

    @mock.patch("catalog.jobs.views.app")
    def test_accepts_finite_metadata_numbers(self, app):
        app.configure_task.return_value.defer.return_value = 4
        metadata = {"n": 1.5, "big": 10**100}

        response = self.post({"kind": "gitpull", "payload": {"ebook": 5, "metadata": metadata}})

        self.assertEqual(response.status_code, 201)
        app.configure_task.return_value.defer.assert_called_once_with(ebook=5, metadata=metadata)

    @mock.patch("catalog.jobs.views.app")
    def test_rejects_bad_request(self, app):
        bodies = [
            {},
            {"payload": {}},
            {"kind": "", "payload": {}},
            {"kind": 5, "payload": {}},
            {"kind": "x" * 129, "payload": {}},
            {"kind": "gitpull", "payload": []},
            {"kind": "gitpull", "payload": "book"},
            {"kind": "gitpull", "payload": {}},
            {"kind": "gitpull", "payload": {"ebook": 0}},
            {"kind": "gitpull", "payload": {"ebook": "123"}},
            {"kind": "gitpull", "payload": {"ebook": 1, "metadata": []}},
            {"kind": "gitpull", "payload": {"ebook": 100000000}},
            [],
        ]
        for body in bodies:
            with self.subTest(body=body):
                response = self.post(body)
                self.assertEqual(response.status_code, 400)

        raw_bad = [
            "{not json",
            '{"kind":"gitpull","payload":{"ebook":1,"metadata":{"x":NaN}}}',
            '{"kind":"gitpull","payload":{"ebook":1,"metadata":{"x":"a\\u0000b"}}}',
            '{"kind":"gitpull","payload":{"ebook":1,"metadata":{"x":1e309}}}',
            '{"kind":"gitpull","payload":{"ebook":1,"metadata":{"x":-1e309}}}',
            '{"kind":"gitpull","payload":{"ebook":1,"metadata":{"n":' + ("9" * 131073) + "}}}",
            "[" * 200 + "]" * 200,
        ]
        for body in raw_bad:
            with self.subTest(raw=body[:40]):
                self.assertEqual(self.post(body, raw=True).status_code, 400)
        app.configure_task.assert_not_called()

    def test_requires_token(self):
        self.assertEqual(self.post(gitpull(), token=None).status_code, 401)
        self.assertEqual(self.post(gitpull(), token="wrong").status_code, 401)

    @override_settings(JOBQUEUE_API_TOKEN="")
    def test_disabled_without_token(self):
        self.assertEqual(self.post(gitpull()).status_code, 503)

    def test_get_is_not_allowed(self):
        response = self.client.get("/api/jobs/", HTTP_AUTHORIZATION="Bearer %s" % TOKEN)
        self.assertEqual(response.status_code, 405)
