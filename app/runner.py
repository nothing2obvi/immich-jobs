import logging
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from croniter import croniter

from app.client import ApiError, ImmichClient, Stopped
from app.state import job_key


LOGGER = logging.getLogger(__name__)


def run_jobs(config, base_url, stop, *, dry_run=True, check_only=False, environ=None, state=None, force=True):
    environ = os.environ if environ is None else environ
    succeeded = failed = skipped = 0
    for job in config.jobs:
        if stop.is_set():
            break
        if not job.enabled:
            LOGGER.debug("[%s] Disabled; skipping", job.name)
            continue
        try:
            key = environ.get(job.api_key_env, "").strip()
            if not key:
                raise ApiError(f"Missing API key environment variable: {job.api_key_env}")
            if not key.isascii() or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in key):
                raise ApiError(f"Invalid API key format in environment variable: {job.api_key_env}")
            client = ImmichClient(base_url, key, stop)
            client.validate(job, require_person_read=config.polling_enabled)
            ids = client.get_person_ids() if config.polling_enabled else None
            key_id = job_key(base_url, job)
            previous = state.get(key_id, dry_run=dry_run) if state is not None else None
            if check_only:
                LOGGER.info("[%s] Configuration, credentials, and recipients verified", job.name)
            elif not force and previous is not None and not ids - previous:
                if ids != previous:
                    state.record(key_id, ids, dry_run=dry_run)
                LOGGER.debug("[%s] No new people; skipping sharing", job.name)
                skipped += 1
                continue
            elif dry_run:
                LOGGER.info("[%s] Dry run: would share people with %s recipients (type=%s, role=%s)",
                            job.name, len(job.recipients), job.type, job.role)
            else:
                LOGGER.info("[%s] Sharing people with %s recipients (type=%s, role=%s)",
                            job.name, len(job.recipients), job.type, job.role)
                client.share(job)
            if not check_only and state is not None and ids is not None:
                state.record(key_id, ids, dry_run=dry_run)
            if not check_only and not dry_run:
                LOGGER.info("[%s] Successfully completed", job.name)
            succeeded += 1
        except Stopped:
            break
        except ApiError as error:
            failed += 1
            LOGGER.error("[%s] %s", job.name, error)
    LOGGER.info("Completed: %s succeeded, %s failed, %s unchanged", succeeded, failed, skipped)
    return failed


def next_cron(config, after):
    base = datetime.fromtimestamp(after, ZoneInfo(config.timezone))
    return croniter(config.cron, base, max_years_between_matches=50).get_next(float)


def run_schedule(config, base_url, stop, *, dry_run=True, state=None, now=time.time, monotonic=time.monotonic):
    if config.run_on_startup:
        LOGGER.info("Startup run")
        run_jobs(config, base_url, stop, dry_run=dry_run, state=state)
    else:
        run_jobs(config, base_url, stop, check_only=True)
    cron_due = next_cron(config, now()) if config.cron_enabled else float("inf")
    poll_due = monotonic() + config.poll_interval_minutes * 60 if config.polling_enabled else float("inf")
    if config.cron_enabled:
        LOGGER.info("Cron enabled: %s (%s)", config.cron, config.timezone)
    if config.polling_enabled:
        LOGGER.info("Polling enabled: every %s minutes", config.poll_interval_minutes)
    if not config.cron_enabled and not config.polling_enabled:
        LOGGER.info("Cron and polling are disabled; waiting for shutdown")
    while not stop.is_set():
        delay = min(cron_due - now(), poll_due - monotonic(), 60)
        if stop.wait(max(0, delay)):
            break
        cron_ready = now() >= cron_due
        poll_ready = monotonic() >= poll_due
        if cron_ready or poll_ready:
            LOGGER.info("%s run", "Cron reconciliation" if cron_ready else "Polling")
            run_jobs(config, base_url, stop, dry_run=dry_run, state=state, force=cron_ready)
            if cron_ready:
                cron_due = next_cron(config, now())
            if poll_ready or cron_ready:
                poll_due = monotonic() + config.poll_interval_minutes * 60 if config.polling_enabled else float("inf")
