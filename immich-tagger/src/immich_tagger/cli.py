from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import logging
import os
from pathlib import Path
import signal
import threading

from .api import ApiError, Client
from .config import ConfigError, load
from .engine import Engine
from .query import Catalog, RuleQuery
from .state import BusyError, State

LOG = logging.getLogger('immich-tagger')


def parser():
    p = argparse.ArgumentParser(description='Periodic rule-based Immich tag synchronization')
    p.add_argument('--config', default=os.environ.get('IMMICH_TAGGER_CONFIG', '/app/config.yaml'))
    p.add_argument('--data', default=os.environ.get('IMMICH_TAGGER_DATA', '/app/data'))
    sub = p.add_subparsers(dest='command', required=True)
    for command in ('validate', 'rules', 'status'):
        sub.add_parser(command)
    check = sub.add_parser('check', help='Read-only connectivity, version and permission checks')
    check.add_argument('--dry-run', action='store_true', help='Require read permissions only')
    for command in ('run', 'daemon'):
        r = sub.add_parser(command)
        r.add_argument('--dry-run', action='store_true')
        if command == 'run':
            r.add_argument('--full', action='store_true')
            r.add_argument('--rule')
    return p


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    args = parser().parse_args(argv)
    stop = threading.Event()
    # Finish the current atomic batch/cycle before exiting; compose gives it time.
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    try:
        config = load(args.config)
        if args.command == 'validate':
            print(f'Configuration valid: {sum(r.enabled for r in config.rules)} enabled rule(s), interval={config.interval}s')
            return 0
        if args.command == 'rules':
            print(json.dumps([asdict(r) for r in config.rules], indent=2))
            return 0
        if args.command == 'status':
            print(json.dumps({'note': 'Only successful live full reconciliations are checkpointed',
                              'state': State(args.data).rules}, indent=2))
            return 0
        dry_run = args.dry_run or config.dry_run
        client = Client(config.url, os.environ.get('IMMICH_API_KEY', ''))
        version = client.connect(dry_run=dry_run)
        if args.command == 'check':
            catalog = Catalog(client.tags())
            for rule in config.rules:
                if rule.enabled:
                    query = RuleQuery(rule, catalog)
                    # Probe real configured combinations without writing.
                    client.search(query.primary, limit=1)
            print(f"Connected to Immich {version['major']}.{version['minor']}.{version['patch']}; required {'read' if dry_run else 'read/write'} permissions present")
            print('Structured tag all/any/none, visibility, tag paths and cursor search available')
            print('Tag association incremental stream: unavailable; exact delta queries used where expressible')
            print('Write endpoints were not exercised; no library modifications made')
            return 0
        engine = Engine(config, client, args.data)
        if args.command == 'run':
            results = engine.cycle(full=args.full, dry_run=dry_run, rule_name=args.rule)
            print(json.dumps([asdict(r) for r in results], indent=2))
            return 1 if any(r.errors for r in results) else 0
        LOG.info('[immich-tagger] Started%s', ' [DRY RUN]' if dry_run else '')
        LOG.info('[immich-tagger] Polling interval: %d seconds', config.interval)
        LOG.info('[immich-tagger] Optimization: %s; review batch: %d; full interval: %ds; enabled rules: %d',
                 'enabled' if config.optimized else 'disabled', config.review_batch_size,
                 config.full_scan_interval, sum(r.enabled for r in config.rules))
        while not stop.is_set():
            try:
                engine.cycle(dry_run=dry_run)
            except BusyError:
                LOG.info('[immich-tagger] Manual cycle active; scheduled cycle skipped')
            # Fixed delay after completion. Slow cycles never create a backlog.
            stop.wait(config.interval)
        LOG.info('[immich-tagger] Stopped')
        return 0
    except (ConfigError, ApiError, BusyError, OSError, ValueError) as exc:
        LOG.error('[immich-tagger] %s', exc)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
