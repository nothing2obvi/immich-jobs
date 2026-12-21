import copy
import io
import json
import logging
import os
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from immich_unarchiver.__main__ import SafeFormatter
from immich_unarchiver.api import ApiError, Client, retry_after_seconds
from immich_unarchiver.config import Config, ConfigError, User, load_config
from immich_unarchiver.service import Runner, Stats


OWNER = "11111111-1111-4111-8111-111111111111"
PARTNER = "22222222-2222-4222-8222-222222222222"
TAG = "33333333-3333-4333-8333-333333333333"
USER = User("bob", "TEST_API_KEY", "test-secret-never-log")


def asset(index, **changes):
    value = {"id": f"00000000-0000-4000-8000-{index:012d}", "ownerId": OWNER,
             "visibility": "archive", "isTrashed": False,
             "tags": [{"id": TAG, "value": "unarchived"}],
             "description": "untouched", "isFavorite": True}
    value.update(changes)
    return value


def config(**changes):
    return replace(Config("http://immich.test/api", (USER,), page_size=2, batch_size=2), **changes)


class FakeClient:
    def __init__(self, items):
        self.items = copy.deepcopy(items)
        self.user = USER
        self.calls = []
        self.tags = [{"id": TAG, "name": "unarchived", "value": "unarchived"}]
        self.rechecks = {}
        self.next_override = False
        self.patch_errors = []
        self.version = {"major": 3, "minor": 4, "patch": 2}

    def backoff(self, error, attempt):
        pass

    def request(self, method, path, body=None):
        self.calls.append((method, path, copy.deepcopy(body)))
        if path == "/server/version":
            return self.version
        if path == "/users/me":
            return {"id": OWNER}
        if path == "/tags":
            return self.tags
        if method == "POST":
            offset = int(body.get("cursor", "0"))
            # Simulate Immich's offset cursor on a result set that could shrink.
            filters = body["filter"]
            matched = [a for a in self.items if a["visibility"] in filters["visibility"]["in"]
                       and not a["isTrashed"]]
            page = copy.deepcopy(matched[offset:offset + body["size"]])
            next_cursor = str(offset + body["size"]) if offset + body["size"] < len(matched) else None
            if self.next_override:
                next_cursor = "2"
            return {"assets": {"items": page, "nextCursor": next_cursor}}
        if method == "GET" and path.startswith("/assets/"):
            asset_id = path.split("/")[-1]
            if asset_id in self.rechecks:
                result = self.rechecks[asset_id]
                if isinstance(result, Exception):
                    raise result
                return copy.deepcopy(result)
            return copy.deepcopy(next(a for a in self.items if a["id"] == asset_id))
        if method == "PATCH":
            if self.patch_errors:
                error, commit = self.patch_errors.pop(0)
                if commit:
                    self._apply(body)
                raise error
            self._apply(body)
            return None
        raise AssertionError((method, path, body))

    def _apply(self, body):
        assert set(body) == {"ids", "visibility"}
        for a in self.items:
            if a["id"] in body["ids"]:
                a["visibility"] = body["visibility"]


class RunnerTests(unittest.TestCase):
    def run_client(self, client, **settings):
        stats = Stats()
        Runner(config(**settings), threading.Event()).run_user(client, stats)
        return stats

    def test_large_paginated_library_batches_and_idempotency(self):
        original = [asset(i) for i in range(1, 1004)]
        client = FakeClient(original)
        stats = self.run_client(client, page_size=100, batch_size=37)
        self.assertEqual((stats.found, stats.unarchived, stats.failures), (1003, 1003, 0))
        writes = [c for c in client.calls if c[0] == "PATCH"]
        self.assertEqual(len(writes), 28)
        self.assertTrue(all(len(c[2]["ids"]) <= 37 for c in writes))
        first_write = next(i for i, c in enumerate(client.calls) if c[0] == "PATCH")
        self.assertTrue(all(c[0] != "POST" for c in client.calls[first_write:]))
        for before, after in zip(original, client.items):
            self.assertEqual(after, {**before, "visibility": "timeline"})
        client.calls.clear()
        second = self.run_client(client)
        self.assertEqual((second.unarchived, second.skipped), (0, 1003))
        self.assertFalse(any(c[0] == "PATCH" for c in client.calls))

    def test_owner_timeline_hidden_locked_and_trash_protection(self):
        client = FakeClient([asset(1), asset(2, ownerId=PARTNER), asset(3, visibility="timeline"),
                             asset(4, visibility="hidden"), asset(5, visibility="locked"),
                             asset(6, isTrashed=True)])
        stats = self.run_client(client)
        self.assertEqual((stats.found, stats.unarchived, stats.skipped), (3, 1, 2))
        self.assertEqual(client.items[0]["visibility"], "timeline")
        self.assertEqual(client.items[1]["visibility"], "archive")
        self.assertEqual(client.items[3]["visibility"], "hidden")
        self.assertTrue(client.items[5]["isTrashed"])

    def test_recheck_rejects_changed_and_incomplete_assets(self):
        changes = [{"visibility": "hidden"}, {"visibility": "locked"}, {"isTrashed": True},
                   {"ownerId": PARTNER}, {"tags": []}, {"visibility": "timeline"},
                   {"isTrashed": None}, {"tags": None}, {"id": asset(999)["id"]},
                   {"tags": [{"id": TAG, "value": "parent/unarchived"}]}]
        client = FakeClient([asset(i) for i in range(1, len(changes) + 1)])
        for a, change in zip(client.items, changes):
            client.rechecks[a["id"]] = {**a, **change}
        stats = self.run_client(client)
        self.assertEqual(stats.skipped, len(changes))
        self.assertEqual(stats.unarchived, 0)

    def test_exact_case_sensitive_full_tag_path(self):
        for value in ("parent/unarchived", "Unarchived", "unarchived-extra"):
            client = FakeClient([asset(1)])
            client.tags[0]["value"] = value
            stats = self.run_client(client)
            self.assertEqual(stats.found, 0)
            self.assertFalse(any(c[0] in ("POST", "PATCH") for c in client.calls))

    def test_dry_run_rechecks_but_never_writes(self):
        client = FakeClient([asset(i) for i in range(1, 8)])
        stats = self.run_client(client, dry_run=True)
        self.assertEqual((stats.found, stats.would_unarchive, stats.unarchived), (7, 7, 0))
        self.assertFalse(any(c[0] == "PATCH" for c in client.calls))

    def test_pagination_cycle_aborts_before_updates(self):
        client = FakeClient([asset(i) for i in range(1, 6)])
        client.next_override = True
        with self.assertRaises(ApiError):
            self.run_client(client)
        self.assertFalse(any(c[0] == "PATCH" for c in client.calls))

    def test_discovery_failure_aborts_before_updates(self):
        client = FakeClient([asset(i) for i in range(1, 6)])
        original = client.request

        def request(method, path, body=None):
            if body and body.get("cursor"):
                raise ApiError("HTTP 503", transient=True)
            return original(method, path, body)

        client.request = request
        with self.assertRaises(ApiError):
            self.run_client(client)
        self.assertFalse(any(c[0] == "PATCH" for c in client.calls))

    def test_write_retry_rechecks_after_uncertain_commit(self):
        client = FakeClient([asset(1), asset(2), asset(3)])
        client.patch_errors = [(ApiError("Network failure", transient=True), True)]
        stats = self.run_client(client)
        self.assertEqual(stats.failures, 0)
        self.assertEqual(stats.skipped, 2)  # Already restored by the unconfirmed first call.
        self.assertTrue(all(a["visibility"] == "timeline" for a in client.items))
        writes = [c for c in client.calls if c[0] == "PATCH"]
        self.assertEqual(len(writes), 2)
        self.assertEqual(writes[1][2]["ids"], [asset(3)["id"]])

    def test_transient_write_retry_and_exhaustion(self):
        client = FakeClient([asset(1), asset(2), asset(3)])
        client.patch_errors = [(ApiError("HTTP 503", transient=True), False)] * 2
        stats = self.run_client(client, retries=1)
        self.assertEqual(stats.failures, 2)
        self.assertEqual(stats.unarchived, 1)  # Later batches still progress.

    def test_recheck_failure_does_not_write_failed_asset(self):
        client = FakeClient([asset(1), asset(2)])
        client.rechecks[asset(1)["id"]] = ApiError("HTTP 404", status=404)
        stats = self.run_client(client)
        self.assertEqual((stats.failures, stats.unarchived), (1, 1))

    def test_immich_four_contract(self):
        client = FakeClient([asset(1)])
        client.version = {"major": 4, "minor": 0, "patch": 0}
        stats = self.run_client(client)
        self.assertEqual(stats.unarchived, 1)

    def test_unsupported_version_fails_before_mutations(self):
        for major, minor in [(2, 5), (3, 1), (5, 0)]:
            client = FakeClient([asset(1)])
            client.version = {"major": major, "minor": minor}
            with self.assertRaises(ApiError):
                self.run_client(client)
            self.assertEqual(len(client.calls), 1)

    def test_process_lock_blocks_second_runner(self):
        import fcntl
        with tempfile.TemporaryDirectory() as directory:
            lock_path = str(Path(directory) / "lock")
            with open(lock_path, "a") as file:
                fcntl.flock(file, fcntl.LOCK_EX)
                runner = Runner(config(), threading.Event(), lock_path=lock_path)
                self.assertFalse(runner.run())

    def test_thread_lock_blocks_overlapping_run(self):
        runner = Runner(config(), threading.Event())
        runner.lock.acquire()
        try:
            self.assertFalse(runner.run())
        finally:
            runner.lock.release()

    def test_multi_user_failure_isolation(self):
        other = User("Other", "OTHER_KEY", "other-secret")
        first, second = FakeClient([]), FakeClient([asset(1)])
        first.version = {"major": 2, "minor": 0}
        second.user = other
        clients = iter([first, second])
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "lock").touch()
            runner = Runner(config(users=(USER, other)), threading.Event(),
                            client_factory=lambda *_: next(clients), lock_path=str(Path(directory) / "lock"))
            self.assertFalse(runner.run())
        self.assertEqual(second.items[0]["visibility"], "timeline")


class TransportTests(unittest.TestCase):
    class Response:
        def __init__(self, payload=b"{}", status=200):
            self.payload, self.status = payload, status

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self):
            return self.payload

    def client(self):
        return Client(config(), USER, threading.Event())

    def test_read_retries_429_503_network_and_timeout(self):
        for error in [HTTPError("url", 429, "secret response", {"Retry-After": "0"}, None),
                      HTTPError("url", 503, "secret response", {}, None),
                      URLError("secret response"), TimeoutError("secret response")]:
            client = self.client()
            with patch.object(client.opener, "open", side_effect=[error, self.Response(b'{"ok":true}')]) as op, patch.object(client, "backoff"):
                self.assertEqual(client.request("GET", "/users/me"), {"ok": True})
                self.assertEqual(op.call_count, 2)

    def test_no_auth_retry_or_secret_in_error(self):
        client = self.client()
        error = HTTPError("secret-url", 401, USER.api_key, {}, None)
        with patch.object(client.opener, "open", side_effect=error) as op:
            with self.assertRaises(ApiError) as caught:
                client.request("GET", "/users/me")
        self.assertEqual(str(caught.exception), "HTTP 401")
        self.assertEqual(op.call_count, 1)

    def test_write_not_blindly_retried_in_transport(self):
        client = self.client()
        with patch.object(client.opener, "open", side_effect=URLError("secret")) as op:
            with self.assertRaises(ApiError):
                client.request("PATCH", "/assets", {"ids": [asset(1)["id"]], "visibility": "timeline"})
        self.assertEqual(op.call_count, 1)

    def test_reject_delete_tags_and_extra_properties(self):
        client = self.client()
        for args in [("DELETE", "/assets", {"ids": []}), ("PUT", "/tags", {}),
                     ("PATCH", "/assets", {"ids": [], "visibility": "timeline", "isFavorite": False})]:
            with self.assertRaises(ApiError):
                client.request(*args)

    def test_invalid_json_fails_closed(self):
        client = self.client()
        with patch.object(client.opener, "open", return_value=self.Response(b"not json")):
            with self.assertRaises(ApiError):
                client.request("GET", "/users/me")

    def test_redirects_are_not_followed(self):
        from immich_unarchiver.api import NoRedirect
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "", {}, "http://other"))

    def test_retry_after_bounds(self):
        self.assertEqual(retry_after_seconds("9999"), 120)
        self.assertEqual(retry_after_seconds("-5"), 0)
        self.assertIsNone(retry_after_seconds("invalid"))

    def test_secret_redaction_and_timezone(self):
        record = logging.LogRecord("test", logging.INFO, "", 0, "key=%s", (USER.api_key,), None)
        formatted = SafeFormatter("America/Phoenix", [USER.api_key]).format(record)
        self.assertNotIn(USER.api_key, formatted)
        self.assertIn("[REDACTED]", formatted)
        self.assertIn("-07:00", formatted)
        self.assertNotIn(USER.api_key, repr(USER))


class ConfigTests(unittest.TestCase):
    def load(self, content):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"TEST_API_KEY": USER.api_key}):
            file = Path(directory) / "config.yaml"
            file.write_text(content)
            return load_config(str(file))

    BASE = "immich:\n  url: http://immich.test\nusers:\n  - name: bob\n    api_key_env: TEST_API_KEY\n"

    def test_defaults_and_api_url(self):
        c = self.load(self.BASE)
        self.assertEqual(c.interval_minutes, 1)
        self.assertEqual(c.url, "http://immich.test/api")
        self.assertEqual(self.load(self.BASE.replace("http://immich.test", "http://immich.test/prefix/api/")).url,
                         "http://immich.test/prefix/api")

    def test_invalid_configuration_rejected(self):
        additions = ["schedule: {interval_minutes: 0}", "schedule: {interval_minutes: .inf}",
                     "schedule: {run_on_startup: 'false'}", "schedule: {timezone: Unknown/Invalid}",
                     "api: {page_size: 1001}", "api: {batch_size: 2.5}", "defaults: {dry_run: nope}",
                     "defaults: {unknown: true}", "unknown: true"]
        for value in additions:
            with self.subTest(value=value), self.assertRaises(ConfigError):
                self.load(self.BASE + value + "\n")
        with self.assertRaises(ConfigError):
            self.load(self.BASE.replace("http://immich.test", "http://user:password@immich.test"))
        with self.assertRaises(ConfigError):
            self.load(self.BASE.replace("TEST_API_KEY", "MISSING_IMMICH_TEST_KEY"))


if __name__ == "__main__":
    unittest.main()
