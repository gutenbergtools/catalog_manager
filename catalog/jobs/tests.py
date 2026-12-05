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
        # The kind is both the task name and its queue.
        app.configure_task.assert_called_once_with("gitpull", queue="gitpull")
        app.configure_task.return_value.defer.assert_called_once_with(ebook=123)

    @mock.patch("catalog.jobs.views.app")
    def test_payload_can_be_empty(self, app):
        app.configure_task.return_value.defer.return_value = 8

        response = self.post({"kind": "cleanup"})

        self.assertEqual(response.status_code, 201)
        app.configure_task.assert_called_once_with("cleanup", queue="cleanup")
        app.configure_task.return_value.defer.assert_called_once_with()

    @mock.patch("catalog.jobs.views.app")
    def test_passes_nested_payload_unchanged(self, app):
        app.configure_task.return_value.defer.return_value = 9
        metadata = {"DATA": {"TITLE": "Birds", "NOTIFY": ["reader@example.org"]}}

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
            [],
        ]
        for body in bodies:
            with self.subTest(body=body):
                response = self.post(body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], 'Send {"kind": "gitpull", "payload": {...}}.')

        self.assertEqual(self.post("{not json", raw=True).status_code, 400)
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
