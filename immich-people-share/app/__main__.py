import argparse
import logging
import os
import signal
import threading

from app import __version__
from app.config import ConfigError, api_base_url, env_boolean, load_config
from app.runner import run_jobs, run_schedule
from app.state import StateStore


class RedactSecrets(logging.Filter):
    def __init__(self, secrets):
        super().__init__()
        self.secrets = sorted({s for s in secrets if s}, key=len, reverse=True)

    def filter(self, record):
        message = record.getMessage()
        for secret in self.secrets:
            message = message.replace(secret, "[REDACTED]")
        record.msg = message
        record.args = ()
        return True


def main(argv=None):
    parser = argparse.ArgumentParser(description="Automatically share Immich people between users")
    parser.add_argument("--version", action="version", version=__version__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--once", action="store_true", help="Run all enabled jobs once and exit")
    modes.add_argument("--check-config", action="store_true", help="Validate config, API keys, and recipients without writes")
    parser.add_argument("--dry-run", action="store_true", help="Validate and log intended sharing without writes")
    parser.add_argument("--config", default="config.yml", help="Configuration path (default: ./config.yml)")
    parser.add_argument("--state-file", default="data/state.json", help="Polling state path (default: ./data/state.json)")
    args = parser.parse_args(argv)
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)-7s %(message)s"))
    redactor = RedactSecrets([
        value for name, value in os.environ.items()
        if any(word in name.upper() for word in ("KEY", "TOKEN", "SECRET", "PASSWORD"))
    ])
    handler.addFilter(redactor)
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logger = logging.getLogger(__name__)
    stop = threading.Event()
    previous_handlers = {}

    def shutdown(signum, frame):
        stop.set()

    try:
        level = os.environ.get("LOG_LEVEL", "INFO").upper()
        if level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            raise ConfigError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR, or CRITICAL")
        logging.getLogger().setLevel(level)
        config = load_config(args.config)
        redactor.secrets.extend(os.environ[job.api_key_env] for job in config.jobs if os.environ.get(job.api_key_env))
        base_url = api_base_url(os.environ.get("IMMICH_URL", ""))
        dry_run = env_boolean(os.environ.get("DRY_RUN", "true"), "DRY_RUN") or args.dry_run
        state = StateStore(args.state_file) if config.polling_enabled and not args.check_config else None
        for signum in (signal.SIGTERM, signal.SIGINT):
            previous_handlers[signum] = signal.signal(signum, shutdown)
        logger.info("Immich People Share started")
        logger.info("Loaded %s sharing jobs (%s enabled)", len(config.jobs), sum(j.enabled for j in config.jobs))
        logger.info("Dry run: %s", "enabled (no changes will be made)" if dry_run else "disabled")
        if args.once or args.check_config:
            failed = run_jobs(config, base_url, stop, dry_run=dry_run, check_only=args.check_config, state=state)
            return 0 if stop.is_set() else int(bool(failed))
        run_schedule(config, base_url, stop, dry_run=dry_run, state=state)
        logger.info("Immich People Share stopped")
        return 0
    except ConfigError as error:
        logger.error("Configuration error: %s", error)
        return 2
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)


if __name__ == "__main__":
    raise SystemExit(main())
