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
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import yaml

from app.__main__ import RedactSecrets, main
from app.client import ApiError, ImmichClient, NoRedirects, Stopped
from app.config import Config, ConfigError, Job, api_base_url, env_boolean, load_config
from app.runner import run_jobs, run_schedule


SOURCE = "11111111-1111-4111-8111-111111111111"
SOURCE_B = "22222222-2222-4222-8222-222222222222"
RECIPIENT = "33333333-3333-4333-8333-333333333333"
RECIPIENT_B = "44444444-4444-4444-8444-444444444444"
GROUP = "55555555-5555-4555-8555-555555555555"
BASE = "https://immich.example/api"
JOB = Job("User A", SOURCE, "KEY_A", (RECIPIENT, RECIPIENT_B))
ENV = {"KEY_A": "secret-a", "KEY_B": "secret-b"}
PERMISSIONS = ["user.read", "clusterGroup.read", "person.update"]


def config_dict():
    return {
        "schedule": {"run_on_startup": True},
        "polling": {"interval_minutes": 10},
        "defaults": {"type": "everyone", "role": "admin"},
        "jobs": [{"name": "User A", "source_user_id": SOURCE, "api_key_env": "KEY_A",
                  "recipients": [RECIPIENT, RECIPIENT_B]}],
    }


class ConfigTests(unittest.TestCase):
    def load(self, data):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yml"
            path.write_text(yaml.safe_dump(data))
            return load_config(path)

    def test_defaults_and_multiple_recipients(self):
        config = self.load(config_dict())
        self.assertEqual(config.jobs[0], JOB)
        self.assertEqual(config.poll_interval_minutes, 10)

    def test_single_recipient_deduplication_and_case(self):
        data = config_dict()
        data["jobs"][0]["recipients"] = [RECIPIENT_B.upper(), RECIPIENT_B]
        self.assertEqual(self.load(data).jobs[0].recipients, (RECIPIENT_B,))

    def test_overrides_and_disabled(self):
        data = config_dict()
        data["jobs"][0].update(role="read", type="everyone", enabled=False)
        self.assertEqual(self.load(data).jobs[0].role, "read")
        self.assertFalse(self.load(data).jobs[0].enabled)

    def test_invalid_required_fields(self):
        for field in ("name", "source_user_id", "api_key_env", "recipients"):
            with self.subTest(field=field):
                data = config_dict()
                del data["jobs"][0][field]
                with self.assertRaises(ConfigError):
                    self.load(data)

    def test_invalid_job_values(self):
        cases = [("source_user_id", "not-a-uuid"), ("recipients", ["invalid"]),
                 ("recipients", [SOURCE]), ("recipients", []), ("recipients", RECIPIENT),
                 ("api_key_env", "bad name"), ("enabled", "false"), ("role", "owner"),
                 ("type", "named"), ("role", []), ("name", "bad\nname")]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                data = config_dict()
                data["jobs"][0][field] = value
                with self.assertRaises(ConfigError):
                    self.load(data)

    def test_invalid_schedule(self):
        for interval in (0, -1, True, "360", None, float("inf"), float("nan"), 525601):
            with self.subTest(interval=interval):
                data = config_dict()
                data["polling"]["interval_minutes"] = interval
                with self.assertRaises(ConfigError):
                    self.load(data)
        data = config_dict()
        data["schedule"]["run_on_startup"] = "true"
        with self.assertRaises(ConfigError):
            self.load(data)

    def test_invalid_structure_and_typos(self):
        for data in (None, [], {"jobs": []}, {"jobs": {}}, {"jobs": [None]},
                     {**config_dict(), "typo": True}, {**config_dict(), "schedule": None},
                     {**config_dict(), "defaults": {"role": "owner"}}):
            with self.subTest(data=data), self.assertRaises(ConfigError):
                self.load(data)

    def test_conflicting_roles_rejected(self):
        data = config_dict()
        second = copy.deepcopy(data["jobs"][0])
        second["role"] = "read"
        data["jobs"].append(second)
        with self.assertRaisesRegex(ConfigError, "conflicting roles"):
            self.load(data)

    def test_duplicate_yaml_keys_and_syntax_do_not_leak(self):
        for value in ("jobs: []\njobs: []", "key: [secret-test", "? [key]\n: value"):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "config.yml"
                path.write_text(value)
                with self.assertRaises(ConfigError) as error:
                    load_config(path)
                self.assertNotIn("secret-test", str(error.exception))

    def test_url_normalization(self):
        for url in ("https://immich.example", "https://immich.example/", BASE, BASE + "/"):
            self.assertEqual(api_base_url(url), BASE)
        self.assertEqual(api_base_url("https://example.org/immich/"), "https://example.org/immich/api")

    def test_invalid_url_and_env_boolean(self):
        for value in ("", "ftp://example.org", "https://user:secret@example.org", "http://x:bad",
                      "http://example.org/?key=secret", "http://example.org/#fragment", "http://exa mple.org"):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                api_base_url(value)
        self.assertTrue(env_boolean("TRUE", "DRY_RUN"))
        self.assertFalse(env_boolean("false", "DRY_RUN"))
        with self.assertRaises(ConfigError):
            env_boolean("yes", "DRY_RUN")


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.client = ImmichClient(BASE, ENV["KEY_A"], self.stop)
        self.client.opener = Mock()

    def response(self, body):
        response = Mock()
        response.__enter__ = Mock(return_value=io.BytesIO(json.dumps(body).encode()))
        response.__exit__ = Mock(return_value=False)
        return response

    def test_bulk_payload_and_authentication(self):
        self.client.opener.open.return_value = self.response(None)
        self.client.share(JOB)
        request = self.client.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, BASE + "/people/users")
        self.assertEqual(request.method, "PUT")
        self.assertEqual(request.get_header("X-api-key"), ENV["KEY_A"])
        self.assertEqual(json.loads(request.data), {
            "type": "everyone", "role": "admin", "sharedWithIds": [RECIPIENT, RECIPIENT_B],
        })
        self.assertEqual(self.client.opener.open.call_args.kwargs["timeout"], 30)

    def test_single_recipient_and_each_role(self):
        for role in ("read", "write", "admin"):
            with self.subTest(role=role):
                self.client.opener.open.return_value = self.response(None)
                self.client.share(replace(JOB, recipients=(RECIPIENT,), role=role))
                request = self.client.opener.open.call_args.args[0]
                self.assertEqual(json.loads(request.data), {
                    "type": "everyone", "role": role, "sharedWithIds": [RECIPIENT],
                })

    def validate_with(self, key_info=None, user=None, members=None):
        values = [key_info if key_info is not None else {"permissions": PERMISSIONS},
                  user if user is not None else {"id": SOURCE, "clusterGroupId": GROUP},
                  members if members is not None else [{"id": RECIPIENT}, {"id": RECIPIENT_B}]]
        self.client.opener.open.side_effect = [self.response(value) for value in values]
        self.client.validate(JOB)

    def test_validate_identity_permissions_and_cluster(self):
        self.validate_with()
        self.assertEqual([c.args[0].full_url for c in self.client.opener.open.call_args_list], [
            BASE + "/api-keys/me", BASE + "/users/me", BASE + f"/cluster-groups/{GROUP}/users",
        ])

    def test_all_permissions_accepted(self):
        self.validate_with(key_info={"permissions": ["all"]})

    def test_missing_permission(self):
        with self.assertRaisesRegex(ApiError, "person.update"):
            self.validate_with(key_info={"permissions": ["user.read", "clusterGroup.read"]})

    def test_wrong_key_owner(self):
        with self.assertRaisesRegex(ApiError, "owner does not match"):
            self.validate_with(user={"id": SOURCE_B, "clusterGroupId": GROUP})
        self.assertEqual(self.client.opener.open.call_count, 2)

    def test_wrong_cluster_group(self):
        with self.assertRaisesRegex(ApiError, "same|source user's cluster group"):
            self.validate_with(members=[{"id": RECIPIENT}])

    def test_missing_cluster(self):
        with self.assertRaisesRegex(ApiError, "no valid cluster"):
            self.validate_with(user={"id": SOURCE})

    def test_malformed_responses(self):
        for args in ({"key_info": []}, {"key_info": {"permissions": [None]}},
                     {"user": {"id": None}}, {"members": {}}, {"members": [None]}):
            with self.subTest(args=args), self.assertRaises(ApiError):
                self.validate_with(**args)

    def test_permanent_http_errors_no_retry_or_body_leak(self):
        for status in (400, 401, 403, 404, 302, 422):
            with self.subTest(status=status):
                self.client.opener.open.reset_mock()
                self.client.opener.open.side_effect = HTTPError(BASE, status, "secret-a", {}, io.BytesIO(b"secret-a"))
                with self.assertRaises(ApiError) as error:
                    self.client.share(JOB)
                self.assertIn(str(status), str(error.exception))
                self.assertNotIn("secret-a", str(error.exception))
                self.assertEqual(self.client.opener.open.call_count, 1)

    def test_temporary_failure_retried_with_identical_payload(self):
        self.client.opener.open.side_effect = [HTTPError(BASE, 503, "temporary", {}, None), self.response(None)]
        with patch.object(self.stop, "wait", return_value=False) as wait:
            self.client.share(JOB)
        wait.assert_called_once_with(1)
        self.assertEqual(self.client.opener.open.call_count, 2)
        first, second = self.client.opener.open.call_args_list
        self.assertEqual(first.args[0].data, second.args[0].data)

    def test_retry_exhaustion(self):
        for error in (URLError("secret-a"), TimeoutError(), HTTPError(BASE, 429, "busy", {}, None)):
            with self.subTest(error=type(error)), patch.object(self.stop, "wait", return_value=False) as wait:
                self.client.opener.open.reset_mock()
                self.client.opener.open.side_effect = error
                with self.assertRaisesRegex(ApiError, "after 3 attempts"):
                    self.client.share(JOB)
                self.assertEqual(self.client.opener.open.call_count, 3)
                self.assertEqual([c.args[0] for c in wait.call_args_list], [1, 2])

    def test_stop_interrupts_retry_and_prevents_requests(self):
        self.client.opener.open.side_effect = URLError("down")
        with patch.object(self.stop, "wait", return_value=True), self.assertRaises(Stopped):
            self.client.share(JOB)
        self.stop.set()
        self.client.opener.open.reset_mock()
        with self.assertRaises(Stopped):
            self.client.share(JOB)
        self.client.opener.open.assert_not_called()

    def test_invalid_json(self):
        response = self.response({})
        response.__enter__.return_value = io.BytesIO(b"not-json-secret")
        self.client.opener.open.return_value = response
        with self.assertRaisesRegex(ApiError, "invalid JSON"):
            self.client.request("GET", "/users/me")

    def test_redirects_disabled(self):
        self.assertIsNone(NoRedirects().redirect_request(None, None, 302, "", {}, "https://other.example"))


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.config = Config((JOB, replace(JOB, name="User B", source_user_id=SOURCE_B, api_key_env="KEY_B")))
        self.client_patch = patch("app.runner.ImmichClient")
        self.client_class = self.client_patch.start()
        self.client_class.return_value.get_person_ids.return_value = {SOURCE}
        self.addCleanup(self.client_patch.stop)

    def run_jobs(self, **kwargs):
        kwargs.setdefault("dry_run", False)
        return run_jobs(self.config, BASE, self.stop, environ=ENV, **kwargs)

    def test_multiple_source_keys_used(self):
        self.assertEqual(self.run_jobs(), 0)
        self.assertEqual([c.args[1] for c in self.client_class.call_args_list], ["secret-a", "secret-b"])
        self.assertEqual(self.client_class.return_value.share.call_count, 2)

    def test_missing_key_continues_to_next_job(self):
        failed = run_jobs(self.config, BASE, self.stop, environ={"KEY_B": "secret-b"}, dry_run=False)
        self.assertEqual(failed, 1)
        self.client_class.assert_called_once_with(BASE, "secret-b", self.stop)
        self.client_class.return_value.share.assert_called_once_with(self.config.jobs[1])

    def test_invalid_key(self):
        for key in ("bad\nkey", "bad key", "bad\x7fkey", "ñ"):
            with self.subTest(key=key):
                self.assertEqual(run_jobs(Config((JOB,)), BASE, self.stop, environ={"KEY_A": key}), 1)
        self.client_class.assert_not_called()

    def test_http_failure_does_not_block_next_source(self):
        self.client_class.return_value.validate.side_effect = [ApiError("Authentication failed"), None]
        self.assertEqual(self.run_jobs(), 1)
        self.client_class.return_value.share.assert_called_once_with(self.config.jobs[1])

    def test_put_failure_continues(self):
        self.client_class.return_value.share.side_effect = [ApiError("HTTP 400"), None]
        self.assertEqual(self.run_jobs(), 1)
        self.assertEqual(self.client_class.return_value.share.call_count, 2)

    def test_dry_run_and_check_config_validate_without_writes(self):
        for mode in ({"dry_run": True}, {"check_only": True}):
            with self.subTest(mode=mode):
                self.client_class.reset_mock()
                self.assertEqual(self.run_jobs(**mode), 0)
                self.assertEqual(self.client_class.return_value.validate.call_count, 2)
                self.client_class.return_value.share.assert_not_called()

    def test_disabled_job_needs_no_key(self):
        self.assertEqual(run_jobs(Config((replace(JOB, enabled=False),)), BASE, self.stop, environ={}), 0)
        self.client_class.assert_not_called()

    def test_repeated_operations_resubmit_bulk_request(self):
        self.run_jobs()
        self.run_jobs()
        self.assertEqual(self.client_class.return_value.share.call_count, 4)

    def test_stopping_skips_remaining_jobs(self):
        self.client_class.return_value.validate.side_effect = Stopped
        self.assertEqual(self.run_jobs(), 0)
        self.assertEqual(self.client_class.call_count, 1)
        self.client_class.return_value.share.assert_not_called()


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "config.yml"
        self.path.write_text(yaml.safe_dump(config_dict()))
        self.env = patch.dict(os.environ, {"IMMICH_URL": BASE, "LOG_LEVEL": "INFO", "DRY_RUN": "false", **ENV})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(lambda: logging.getLogger().handlers.clear())

    def test_once_and_dry_run_env(self):
        with patch("app.__main__.run_jobs", return_value=0) as run, patch.dict(os.environ, {"DRY_RUN": "true"}):
            self.assertEqual(main(["--config", str(self.path), "--once"]), 0)
        self.assertTrue(run.call_args.kwargs["dry_run"])

    def test_check_config_and_failure_exit(self):
        with patch("app.__main__.run_jobs", return_value=1) as run:
            self.assertEqual(main(["--config", str(self.path), "--check-config"]), 1)
        self.assertTrue(run.call_args.kwargs["check_only"])

    def test_cli_dry_run(self):
        with patch("app.__main__.run_jobs", return_value=0) as run:
            self.assertEqual(main(["--config", str(self.path), "--once", "--dry-run"]), 0)
        self.assertTrue(run.call_args.kwargs["dry_run"])

    def test_bad_config_exit(self):
        self.path.write_text("jobs: []")
        self.assertEqual(main(["--config", str(self.path), "--check-config"]), 2)

    def test_invalid_env_exit(self):
        for name, value in (("LOG_LEVEL", "TRACE"), ("DRY_RUN", "yes"), ("IMMICH_URL", "")):
            with self.subTest(name=name), patch.dict(os.environ, {name: value}):
                self.assertEqual(main(["--config", str(self.path), "--once"]), 2)

    def test_secrets_redacted(self):
        record = logging.LogRecord("test", logging.ERROR, "", 0, "Error %s", ("secret-a",), None)
        RedactSecrets(["secret-a"]).filter(record)
        self.assertEqual(record.getMessage(), "Error [REDACTED]")


if __name__ == "__main__":
    unittest.main()
