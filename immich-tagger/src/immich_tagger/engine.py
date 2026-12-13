"""Sequential, idempotent planning and bulk association mutations."""
from dataclasses import asdict, dataclass
import hashlib
import json
import logging
import time

from .api import ApiError
from .query import Catalog, RuleQuery, chunks
from .state import State, cycle_lock

LOG = logging.getLogger('immich-tagger')


@dataclass
class Result:
    rule: str
    mode: str
    dry_run: bool
    evaluated: int = 0
    review_evaluated: int = 0
    added: int = 0
    removed: int = 0
    errors: int = 0
    requests: int = 0
    duration: float = 0
    discovery_bounded: bool = False
    exact_tag_fallback: bool = False


class Engine:
    def __init__(self, config, client, data, *, clock=time.time):
        self.config, self.client, self.data, self.clock = config, client, data, clock

    @staticmethod
    def _invalidate(state, name, prefix, result):
        state.rules.pop(name, None)
        try:
            state.save()
        except OSError:
            result.errors += 1
            LOG.error('%s Cannot persist checkpoint invalidation; fix data-directory permissions', prefix)

    def cycle(self, *, full=False, dry_run=False, rule_name=None):
        dry_run = dry_run or self.config.dry_run
        selected = [r for r in self.config.rules if r.enabled and (rule_name is None or r.name == rule_name)]
        if rule_name and not selected:
            raise ValueError(f'No enabled rule named {rule_name}')
        results = []
        with cycle_lock(self.data):
            state = State(self.data)
            # Any upstream rule change must invalidate downstream predicates too.
            config_hash = hashlib.sha256(json.dumps([asdict(r) for r in self.config.rules if r.enabled], sort_keys=True).encode()).hexdigest()
            for rule in selected:
                start = time.monotonic()
                requests = self.client.requests
                fingerprint = rule.fingerprint(self.config.url, self.client.owner) + config_hash
                previous = state.rules.get(rule.name, {})
                last_full = previous.get('last_full', 0)
                now = self.clock()
                complete = (full or not self.config.optimized or previous.get('fingerprint') != fingerprint
                            or last_full > now or now - last_full >= self.config.full_scan_interval)
                result = Result(rule.name, 'full' if complete else 'optimized', dry_run)
                prefix = f'[{rule.name}]' + (' [DRY RUN]' if dry_run else '')
                LOG.info('%s Starting %s', prefix, 'full reconciliation' if complete else 'optimized synchronization')
                try:
                    catalog = Catalog(self.client.tags())
                    query = RuleQuery(rule, catalog)
                    result.exact_tag_fallback = query.local_tags
                    if query.local_tags:
                        LOG.info('%s Exact parent-tag semantics require asset-detail lookups; routine discovery and queue review are bounded', prefix)
                    # Exact negative queries catch out-of-order review changes as
                    # well as the bounded queue. No records are treated as absent
                    # simply because they weren't in the queue.
                    queue = {} if complete else query.destination_assets(self.client, self.config.review_batch_size)
                    result.review_evaluated = len(queue)
                    limit = None
                    if not complete and (query.extra_groups or query.local_tags):
                        limit = self.config.review_batch_size
                        result.discovery_bounded = True
                    additions = query.qualifying(self.client, limit=limit)
                    removals = query.invalid(self.client, ids=list(queue) if query.local_tags and not complete else None) if rule.sync else {}
                    result.evaluated = len(set(queue) | set(additions) | set(removals))
                    if dry_run:
                        result.added, result.removed = len(additions), len(removals)
                    else:
                        if not query.destination:
                            query.destination = catalog.ensure(self.client, rule.apply_tag)
                        # Both plans were fully retrieved before the first write.
                        for add, candidates in ((True, additions), (False, removals)):
                            for batch in chunks(sorted(candidates), 100):
                                # Query fresh ownership/visibility/trash/membership
                                # just before each bulk mutation, reducing races.
                                current = (query.qualifying(self.client, ids=batch) if add
                                           else query.invalid(self.client, ids=batch))
                                ids = sorted(set(batch) & current.keys())
                                if not ids:
                                    continue
                                count, failures = self.client.mutate(query.destination, ids, add)
                                if add:
                                    result.added += count
                                else:
                                    result.removed += count
                                result.errors += len(failures)
                                if failures:
                                    LOG.error('%s %d association operations failed; successful writes retained', prefix, len(failures))
                        if complete and not result.errors:
                            state.rules[rule.name] = {'fingerprint': fingerprint, 'last_full': self.clock()}
                            state.save()
                    if complete and result.errors and not dry_run:
                        self._invalidate(state, rule.name, prefix, result)
                except (ApiError, OSError, ValueError) as exc:
                    result.errors += 1
                    LOG.error('%s %s', prefix, exc)
                    if complete and not dry_run:
                        self._invalidate(state, rule.name, prefix, result)
                finally:
                    result.duration = round(time.monotonic() - start, 3)
                    result.requests = self.client.requests - requests
                    LOG.info('%s Mode=%s evaluated=%d review_queue=%d tags_%s=%d tags_%s=%d requests=%d errors=%d duration=%.3fs',
                             prefix, result.mode, result.evaluated, result.review_evaluated,
                             'would_add' if dry_run else 'added', result.added,
                             'would_remove' if dry_run else 'removed', result.removed,
                             result.requests, result.errors, result.duration)
                    if result.discovery_bounded:
                        LOG.info('%s Complex tag predicates: discovery limited to %d candidates; full reconciliation covers the remainder',
                                 prefix, self.config.review_batch_size)
                    entry = state.rules.get(rule.name)
                    if entry:
                        LOG.info('%s Last successful full: %s; next due: %s', prefix,
                                 time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(entry['last_full'])),
                                 time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(entry['last_full'] + self.config.full_scan_interval)))
                    elif complete:
                        LOG.info('%s Full reconciliation %s', prefix,
                                 'preview only; live full reconciliation still required' if dry_run else 'not checkpointed; will retry')
                    results.append(result)
        return results
