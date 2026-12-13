import argparse
import logging
import os
import signal
import sys
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import ConfigError, load_config
from .service import Runner


class SafeFormatter(logging.Formatter):
    def __init__(self, timezone, secrets):
        super().__init__("%(asctime)s %(levelname)s %(message)s")
        self.timezone, self.secrets = ZoneInfo(timezone), secrets

    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created, self.timezone).isoformat(timespec="seconds")

    def format(self, record):
        text = super().format(record)
        for secret in self.secrets:
            if secret:
                text = text.replace(secret, "[REDACTED]")
        return text


def main():
    parser = argparse.ArgumentParser(description="Unarchive explicitly tagged Immich assets")
    parser.add_argument("--config", default=os.environ.get("CONFIG_PATH", "/config/config.yaml"))
    parser.add_argument("--once", action="store_true", help="Run once and exit (nonzero on failure)")
    parser.add_argument("--dry-run", action="store_true", help="Force read-only operation")
    args = parser.parse_args()
    try:
        config = load_config(args.config)
    except ConfigError as error:
        # Config errors contain field labels only, never YAML contents or key values.
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(SafeFormatter(config.timezone, [u.api_key for u in config.users]))
    log = logging.getLogger("immich-unarchiver")
    log.handlers = [handler]
    log.setLevel(logging.INFO)
    log.propagate = False
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    runner = Runner(config, stop, dry_run=args.dry_run, lock_path=args.config)
    try:
        if args.once:
            return 0 if runner.run() else 1
        log.info("Service started interval_minutes=%s timezone=%s dry_run=%s",
                 config.interval_minutes, config.timezone, runner.dry_run)
        if config.run_on_startup:
            runner.run()
        # Fixed delay after completion: slow runs never overlap or build a backlog.
        while not stop.wait(config.interval_minutes * 60):
            runner.run()
        log.info("Service stopped")
        return 0
    except OSError:
        log.error("Service failed: unable to access temporary storage or process lock")
        return 1


if __name__ == "__main__":
    sys.exit(main())
