import os
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

from app.__main__ import main
from app.client import ApiError, ImmichClient
from app.config import Config, ConfigError, load_config
from app.runner import next_cron, run_jobs, run_schedule
from app.state import StateStore, job_key
from test_app import BASE, ENV, JOB, PERMISSIONS, RECIPIENT, SOURCE, SOURCE_B


PERSON = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PERSON_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


class PollingConfigTests(unittest.TestCase):
    def load(self, data):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yml"
            path.write_text(yaml.safe_dump(data))
            return load_config(path)

    def test_automatic_defaults(self):
        config = self.load({"jobs": [{"name": JOB.name, "source_user_id": SOURCE,
                                     "api_key_env": "KEY_A", "recipients": [RECIPIENT]}]})
        self.assertTrue(config.run_on_startup)
        self.assertTrue(config.cron_enabled)
        self.assertTrue(config.polling_enabled)
        self.assertEqual(config.cron, "0 * * * *")
        self.assertEqual(config.timezone, "UTC")
        self.assertEqual(config.poll_interval_minutes, 5)

    def test_bad_cron_timezone_and_flags(self):
        base = {"jobs": [{"name": JOB.name, "source_user_id": SOURCE,
                          "api_key_env": "KEY_A", "recipients": [RECIPIENT]}]}
        for section, field, value in [("schedule", "cron", "not cron"),
                                      ("schedule", "cron", "0 0 30 2 *"),
                                      ("schedule", "cron", "0 * * * * *"),
                                      ("schedule", "timezone", "No/SuchZone"),
                                      ("schedule", "cron_enabled", "false"),
                                      ("polling", "enabled", "true")]:
            with self.subTest(field=field, value=value), self.assertRaises(ConfigError):
                self.load({**base, section: {field: value}})


class PeopleApiTests(unittest.TestCase):
    def setUp(self):
        self.client = ImmichClient(BASE, "secret-a", threading.Event())
        self.request = patch.object(self.client, "request").start()
        self.addCleanup(patch.stopall)

    def test_pagination_includes_hidden_and_all_pages(self):
        self.request.side_effect = [{"people": [{"id": PERSON}], "hasNextPage": True},
                                    {"people": [{"id": PERSON_B}], "hasNextPage": False}]
        self.assertEqual(self.client.get_person_ids(), {PERSON, PERSON_B})
        self.assertEqual([call.args for call in self.request.call_args_list], [
            ("GET", "/people?withHidden=true&page=1&size=1000"),
            ("GET", "/people?withHidden=true&page=2&size=1000"),
        ])

    def test_older_response_without_flag(self):
        self.request.return_value = {"people": [{"id": PERSON}]}
        self.assertEqual(self.client.get_person_ids(), {PERSON})

    def test_empty_list(self):
        self.request.return_value = {"people": [], "hasNextPage": False}
        self.assertEqual(self.client.get_person_ids(), set())

    def test_broken_pagination_stops(self):
        self.request.return_value = {"people": [{"id": PERSON}], "hasNextPage": True}
        with self.assertRaisesRegex(ApiError, "no progress"):
            self.client.get_person_ids()
        self.assertEqual(self.request.call_count, 2)

    def test_bad_people_data(self):
        for data in ([], {}, {"people": [None]}, {"people": [{"id": "bad"}]},
                     {"people": [], "hasNextPage": "true"}, {"people": [], "hasNextPage": True}):
            with self.subTest(data=data), self.assertRaises(ApiError):
                self.request.return_value = data
                self.client.get_person_ids()

    def test_person_read_required_only_when_polling(self):
        self.request.return_value = {"permissions": PERMISSIONS}
        with self.assertRaisesRegex(ApiError, "person.read"):
            self.client.validate(JOB, require_person_read=True)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "data" / "state.json"
        self.state = StateStore(self.path)
        self.key = job_key(BASE, JOB)

    def test_atomic_persistence_and_restart(self):
        self.state.record(self.key, {PERSON, PERSON_B}, dry_run=False)
        loaded = StateStore(self.path)
        self.assertEqual(loaded.get(self.key, dry_run=False), {PERSON, PERSON_B})
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertNotIn("secret", self.path.read_text())

    def test_dry_run_does_not_change_applied_state(self):
        self.state.record(self.key, {PERSON}, dry_run=False)
        original = self.path.read_bytes()
        self.state.record(self.key, {PERSON, PERSON_B}, dry_run=True)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.state.get(self.key, dry_run=False), {PERSON})
        self.assertEqual(self.state.get(self.key, dry_run=True), {PERSON, PERSON_B})
        self.assertIsNone(StateStore(self.path).get(self.key, dry_run=True))

    def test_dry_run_never_creates_data_directory(self):
        self.state.record(self.key, {PERSON}, dry_run=True)
        self.assertFalse(self.path.parent.exists())

    def test_state_write_failure_does_not_advance_memory(self):
        with patch("app.state.os.replace", side_effect=OSError), self.assertRaises(ApiError):
            self.state.record(self.key, {PERSON}, dry_run=False)
        self.assertIsNone(self.state.get(self.key, dry_run=False))
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_invalid_state_fails_clearly(self):
        self.path.parent.mkdir()
        for content in ("invalid", "[]", '{"version":2,"jobs":{}}',
                        '{"version":1,"jobs":{"job":["bad"]}}'):
            with self.subTest(content=content), self.assertRaises(ConfigError):
                self.path.write_text(content)
                StateStore(self.path)

    def test_job_identity_tracks_server_source_recipients_role_type(self):
        for base, job in [(BASE + "/other", JOB), (BASE, replace(JOB, source_user_id=SOURCE_B)),
                          (BASE, replace(JOB, recipients=(RECIPIENT,))),
                          (BASE, replace(JOB, role="read")), (BASE, replace(JOB, type="future"))]:
            self.assertNotEqual(self.key, job_key(base, job))
        self.assertEqual(self.key, job_key(BASE, replace(JOB, recipients=tuple(reversed(JOB.recipients)), name="Renamed")))


class PollingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "state.json"
        self.state = StateStore(self.path)
        self.config = Config((JOB,))
        self.stop = threading.Event()
        self.client_class = patch("app.runner.ImmichClient").start()
        self.addCleanup(patch.stopall)
        self.client = self.client_class.return_value
        self.client.get_person_ids.return_value = {PERSON}

    def run_poll(self, **kwargs):
        return run_jobs(self.config, BASE, self.stop, environ=ENV, state=self.state,
                        dry_run=kwargs.pop("dry_run", False), force=kwargs.pop("force", False), **kwargs)

    def test_first_poll_shares_then_unchanged_poll_skips(self):
        self.assertEqual(self.run_poll(), 0)
        self.assertEqual(self.run_poll(), 0)
        self.client.share.assert_called_once_with(JOB)

    def test_new_person_triggers_bulk_share(self):
        self.run_poll()
        self.client.get_person_ids.return_value = {PERSON, PERSON_B}
        self.run_poll()
        self.assertEqual(self.client.share.call_count, 2)
        self.assertEqual(self.state.get(job_key(BASE, JOB), dry_run=False), {PERSON, PERSON_B})

    def test_equal_count_replacement_is_detected(self):
        self.run_poll()
        self.client.get_person_ids.return_value = {PERSON_B}
        self.run_poll()
        self.assertEqual(self.client.share.call_count, 2)

    def test_deletion_does_not_trigger_sharing_but_reappearance_does(self):
        self.run_poll()
        self.client.get_person_ids.return_value = set()
        self.run_poll()
        self.assertEqual(self.client.share.call_count, 1)
        self.client.get_person_ids.return_value = {PERSON}
        self.run_poll()
        self.assertEqual(self.client.share.call_count, 2)

    def test_failed_share_retried_next_poll(self):
        self.client.share.side_effect = [ApiError("HTTP 503"), None]
        self.assertEqual(self.run_poll(), 1)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.run_poll(), 0)
        self.assertEqual(self.client.share.call_count, 2)

    def test_later_page_failure_never_shares_or_advances_state(self):
        self.client.get_person_ids.side_effect = ApiError("HTTP 503")
        self.assertEqual(self.run_poll(), 1)
        self.client.share.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_restart_retains_successful_ids(self):
        self.run_poll()
        self.state = StateStore(self.path)
        self.run_poll()
        self.client.share.assert_called_once()

    def test_dry_run_skips_unchanged_but_does_not_mark_as_shared(self):
        self.run_poll(dry_run=True)
        self.run_poll(dry_run=True)
        self.client.share.assert_not_called()
        self.assertFalse(self.path.exists())
        self.run_poll(dry_run=False)
        self.client.share.assert_called_once()

    def test_config_changes_trigger_sync(self):
        self.run_poll()
        self.config = Config((replace(JOB, role="read"),))
        self.run_poll()
        self.assertEqual(self.client.share.call_count, 2)

    def test_full_reconciliation_runs_despite_unchanged_ids(self):
        self.run_poll()
        self.run_poll(force=True)
        self.assertEqual(self.client.share.call_count, 2)

    def test_polling_disabled_does_not_request_people(self):
        self.config = replace(self.config, polling_enabled=False)
        self.run_poll(force=True)
        self.client.get_person_ids.assert_not_called()
        self.client.validate.assert_called_once_with(JOB, require_person_read=False)

    def test_multiple_sources_have_independent_state_and_failure(self):
        other = replace(JOB, name="B", source_user_id=SOURCE_B, api_key_env="KEY_B")
        self.config = Config((JOB, other))
        self.client.share.side_effect = [None, ApiError("HTTP 503"), None]
        self.assertEqual(self.run_poll(), 1)
        self.assertEqual(self.run_poll(), 0)
        self.assertEqual(self.client.share.call_count, 3)
        self.assertEqual(len(self.state.applied), 2)


class FakeClock:
    def __init__(self, stop_after):
        self.start = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
        self.elapsed = 0
        self.stop_after = stop_after

    def now(self):
        return self.start + self.elapsed

    def monotonic(self):
        return self.elapsed

    def is_set(self):
        return self.elapsed >= self.stop_after

    def wait(self, seconds):
        self.elapsed += seconds
        return self.is_set()


class ScheduleTests(unittest.TestCase):
    def schedule(self, config, seconds):
        clock = FakeClock(seconds)
        run = Mock(return_value=0)
        with patch("app.runner.run_jobs", run):
            run_schedule(config, BASE, clock, now=clock.now, monotonic=clock.monotonic)
        return run

    def test_startup_runs_by_default_and_is_configurable(self):
        run = self.schedule(Config((JOB,)), 1)
        self.assertEqual(run.call_count, 1)
        self.assertNotIn("check_only", run.call_args.kwargs)
        run = self.schedule(Config((JOB,), run_on_startup=False), 1)
        self.assertEqual(run.call_count, 1)
        self.assertTrue(run.call_args.kwargs["check_only"])

    def test_polling_runs_at_interval_without_forcing(self):
        run = self.schedule(Config((JOB,), cron_enabled=False), 601)
        self.assertEqual(run.call_count, 3)
        self.assertFalse(run.call_args.kwargs["force"])

    def test_hourly_cron_forces_full_reconciliation(self):
        run = self.schedule(Config((JOB,), polling_enabled=False), 3601)
        self.assertEqual(run.call_count, 2)
        self.assertTrue(run.call_args.kwargs["force"])

    def test_simultaneous_cron_and_poll_coalesce(self):
        run = self.schedule(Config((JOB,), poll_interval_minutes=60), 3601)
        self.assertEqual(run.call_count, 2)
        self.assertTrue(run.call_args.kwargs["force"])

    def test_both_triggers_can_be_disabled(self):
        run = self.schedule(Config((JOB,), cron_enabled=False, polling_enabled=False), 7201)
        self.assertEqual(run.call_count, 1)

    def test_cron_in_configured_timezone(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
        due = next_cron(Config((JOB,), cron="0 0 * * *", timezone="America/Phoenix"), base)
        self.assertEqual(datetime.fromtimestamp(due, timezone.utc).hour, 7)

    def test_long_run_skips_missed_cron_ticks_and_never_overlaps(self):
        clock = FakeClock(10801)
        events = []
        def run(*args, **kwargs):
            events.append(clock.elapsed)
            if len(events) == 2:
                clock.elapsed += 4000
            return 1
        with patch("app.runner.run_jobs", side_effect=run):
            run_schedule(Config((JOB,), polling_enabled=False), BASE, clock,
                         now=clock.now, monotonic=clock.monotonic)
        self.assertEqual(events, [0, 3600, 10800])


class DefaultDryRunTests(unittest.TestCase):
    def test_missing_env_defaults_to_dry_run(self):
        with patch.dict(os.environ, {"IMMICH_URL": BASE}, clear=True), \
             patch("app.__main__.load_config", return_value=Config((JOB,), polling_enabled=False)), \
             patch("app.__main__.run_jobs", return_value=0) as run:
            self.assertEqual(main(["--once"]), 0)
        self.assertTrue(run.call_args.kwargs["dry_run"])


if __name__ == "__main__":
    unittest.main()
