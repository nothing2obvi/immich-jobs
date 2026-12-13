from dataclasses import replace
import json
from pathlib import Path
import tempfile
import time
import unittest

from immich_tagger.api import ApiError
from immich_tagger.config import Config, Rule
from immich_tagger.engine import Engine
from immich_tagger.query import Catalog, RuleQuery
from immich_tagger.state import BusyError, State, cycle_lock
from fake import Fake, asset


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.rule = Rule('review', 'queue', visibility='archived', excludes_tags=('done',))
        self.config = Config('http://example.test', (self.rule,))
        self.client = Fake([asset('a'), asset('b'), asset('c', visibility='timeline')])
        self.client.members['done'] = {'b'}

    def run_cycle(self, **kwargs):
        return Engine(self.config, self.client, self.tmp.name).cycle(**kwargs)[0]

    def test_initial_full_idempotent_and_reentry(self):
        first = self.run_cycle()
        self.assertEqual((first.mode, first.added, first.removed, first.errors), ('full', 1, 0, 0))
        self.client.writes.clear()
        second = self.run_cycle()
        self.assertEqual((second.mode, second.added, second.removed), ('optimized', 0, 0))
        self.assertEqual(self.client.writes, [])
        self.client.members['done'].add('a')
        self.assertEqual(self.run_cycle().removed, 1)
        self.client.members['done'].remove('a')
        self.assertEqual(self.run_cycle().added, 1)

    def test_visibility_changes_and_old_date_upload(self):
        self.run_cycle()
        self.client.scalars['visibility']['archive'].remove('a')
        self.client.scalars['visibility']['timeline'].add('a')
        self.client.assets['a']['visibility'] = 'timeline'
        self.assertEqual(self.run_cycle().removed, 1)
        old = asset('000', fileCreatedAt='1900-01-01')
        self.client.assets['000'] = old
        self.client.index(old)
        self.assertEqual(self.run_cycle().added, 1)

    def test_safety_and_external(self):
        assets = [asset('normal'), asset('ext', libraryId='library'), asset('partner', ownerId='other'),
                  asset('hidden', visibility='hidden'), asset('locked', visibility='locked'),
                  asset('trash', isTrashed=True), asset('offline', isOffline=True)]
        self.client = Fake(assets)
        result = self.run_cycle()
        self.assertEqual(result.added, 2)
        self.assertEqual(self.client.members['queue'], {'normal', 'ext'})
        self.client.members['queue'] |= {'partner', 'hidden', 'locked', 'trash'}
        self.client.members['done'] = set(self.client.assets)
        self.run_cycle(full=True)
        self.assertTrue({'partner', 'hidden', 'locked', 'trash'} <= self.client.members['queue'])
        for external, expected in ((True, {'ext'}), (False, {'normal'})):
            self.client.members['done'].clear()
            self.client.members['queue'].clear()
            self.config = replace(self.config, rules=(replace(self.rule, external=external),))
            self.run_cycle(full=True)
            self.assertEqual(self.client.members['queue'], expected)

    def test_missing_safety_fields_no_mutations(self):
        del self.client.assets['a']['ownerId']
        result = self.run_cycle()
        self.assertEqual(result.errors, 1)
        self.assertFalse(self.client.writes)
        self.assertFalse(State(self.tmp.name).rules)

    def test_dry_run_missing_destination(self):
        self.client.catalog = [t for t in self.client.catalog if t['value'] != 'queue']
        result = self.run_cycle(dry_run=True, full=True)
        self.assertEqual((result.added, result.removed, result.errors), (1, 0, 0))
        self.assertFalse(self.client.writes)
        self.assertFalse(State(self.tmp.name).rules)
        self.assertEqual(self.run_cycle().added, 1)
        self.assertEqual(self.client.writes[0], ('create', 'queue'))

    def test_add_only(self):
        self.config = replace(self.config, rules=(replace(self.rule, sync=False),))
        self.client.members['queue'] = {'b', 'c'}
        result = self.run_cycle()
        self.assertEqual((result.added, result.removed), (1, 0))
        self.assertEqual(self.client.members['queue'], {'a', 'b', 'c'})

    def test_partial_retrieval_never_mutates(self):
        self.client.members['queue'] = {'b'}
        self.client.fail_search = lambda f: 'or' in f
        result = self.run_cycle()
        self.assertEqual(result.errors, 1)
        self.assertFalse(self.client.writes)
        self.assertFalse(State(self.tmp.name).rules)

    def test_partial_mutations_and_full_retry(self):
        self.client.fail_ids = {'a'}
        failed = self.run_cycle()
        self.assertEqual((failed.errors, failed.added), (1, 0))
        self.assertFalse(State(self.tmp.name).rules)
        self.client.fail_ids.clear()
        self.assertEqual(self.run_cycle().mode, 'full')
        self.client.members['queue'].clear()
        self.client.fail_ids = {'a'}
        self.run_cycle(full=True)
        self.assertEqual(self.run_cycle().mode, 'full')

    def test_rule_isolation(self):
        second = Rule('other', 'other')
        self.config = replace(self.config, rules=(self.rule, second))
        self.client.fail_search = lambda f: f.get('visibility', {}).get('eq') == 'archive'
        results = Engine(self.config, self.client, self.tmp.name).cycle()
        self.assertEqual([r.errors for r in results], [1, 0])
        self.assertEqual(results[1].added, 3)

    def test_disabled_and_manual_selection(self):
        self.config = replace(self.config, rules=(self.rule, Rule('disabled', 'other', enabled=False)))
        results = Engine(self.config, self.client, self.tmp.name).cycle(rule_name='review', full=True)
        self.assertEqual(len(results), 1)
        with self.assertRaises(ValueError):
            Engine(self.config, self.client, self.tmp.name).cycle(rule_name='disabled')

    def test_multiple_rules_dependency(self):
        self.config = replace(self.config, rules=(self.rule, Rule('dependent', 'other', has_tags=('queue',))))
        results = Engine(self.config, self.client, self.tmp.name).cycle(full=True)
        self.assertEqual([r.added for r in results], [1, 1])
        self.assertEqual(self.client.members['other'], {'a'})

    def test_state_loss_config_change_and_interval(self):
        self.run_cycle()
        self.assertEqual(self.run_cycle().mode, 'optimized')
        self.config = replace(self.config, rules=(replace(self.rule, favorite=True),))
        self.assertEqual(self.run_cycle().mode, 'full')
        Path(self.tmp.name, 'state.json').write_text('invalid')
        self.assertEqual(self.run_cycle().mode, 'full')
        self.config = replace(self.config, optimized=False)
        self.assertEqual(self.run_cycle().mode, 'full')
        self.assertEqual(self.run_cycle().mode, 'full')
        self.config = replace(self.config, optimized=True)
        state = State(self.tmp.name)
        state.rules['review']['last_full'] -= 86401
        state.save()
        self.assertEqual(self.run_cycle().mode, 'full')

    def test_lock_prevents_overlapping_manual_and_scheduled(self):
        with cycle_lock(self.tmp.name):
            with self.assertRaises(BusyError):
                self.run_cycle()

    def test_revalidation_stops_raced_changes(self):
        original = self.client.search
        calls = 0
        def search(filters, limit=None):
            nonlocal calls
            calls += 1
            if calls == 3:  # additions + removals retrieved; change before revalidation
                self.client.members['done'].add('a')
            return original(filters, limit)
        self.client.search = search
        self.assertEqual(self.run_cycle().added, 0)


class FilteringTests(unittest.TestCase):
    def setUp(self):
        self.client = Fake([asset(str(i)) for i in range(6)],
                           tags=('queue', 'photo', 'landscape', 'street', 'something', 'something/one',
                                 'something/one/two', 'online-something', 'other', 'root/a', 'root/b'))
        self.client.members.update({'photo': {'1', '2', '3'}, 'landscape': {'1'}, 'street': {'2'},
                                    'something': {'3'}, 'something/one': {'4'}, 'something/one/two': {'5'},
                                    'online-something': {'2'}, 'root/a': {'1'}, 'root/b': {'4'}})

    def matching(self, **kwargs):
        query = RuleQuery(Rule('r', 'queue', **kwargs), Catalog(self.client.tags()))
        return set(query.qualifying(self.client))

    def test_all_any_exclude_and_missing(self):
        self.assertEqual(self.matching(has_tags=('photo', 'landscape')), {'1'})
        self.assertEqual(self.matching(has_tags=('photo',), has_any_tags=('landscape', 'street')), {'1', '2'})
        self.assertEqual(self.matching(has_tags=('photo',), excludes_tags=('something',)), {'1', '2'})
        self.assertFalse(self.matching(has_tags=('missing',)))
        self.assertFalse(self.matching(has_any_tags=('missing',)))
        self.assertEqual(self.matching(excludes_tags=('missing',)), set('012345'))

    def test_hierarchical_exact_and_descendants(self):
        self.assertEqual(self.matching(has_tags=('something',)), {'3'})
        self.assertEqual(self.matching(has_tags=('something/*',)), {'4', '5'})
        self.assertEqual(self.matching(excludes_tags=('something', 'something/*')), {'0', '1', '2'})
        self.assertEqual(self.matching(has_any_tags=('something/*', 'landscape')), {'1', '4', '5'})
        self.assertEqual(self.matching(has_tags=('something/*', 'root/*')), {'4'})

    def test_no_tags_and_any_tag_ignore_destination(self):
        self.client.members['queue'] = {'0', '1'}
        self.assertEqual(self.matching(tagged=False), set()) # 0 already in destination
        q = RuleQuery(Rule('r', 'queue', tagged=False), Catalog(self.client.tags()))
        self.assertEqual(set(q.invalid(self.client)), {'1'})
        self.client.members['queue'].clear()
        self.assertEqual(self.matching(tagged=False), {'0'})
        self.assertEqual(self.matching(tagged=True), set('12345'))

    def test_type_favorite_and_visibility(self):
        a = self.client.assets['1']
        for field, value in [('type', 'VIDEO'), ('isFavorite', True), ('visibility', 'timeline')]:
            self.client.scalars[field][a[field]].remove('1')
            a[field] = value
            self.client.scalars[field][value].add('1')
        self.assertEqual(self.matching(type='video', favorite=True, visibility='timeline'), {'1'})

    def test_empty_catalog_no_tags_rules(self):
        self.client.catalog = []
        self.assertEqual(self.matching(tagged=False), set('012345'))
        self.assertFalse(self.matching(tagged=True))

    def test_catalog_failures_not_missing_tags(self):
        for tags in ([{'id': 'x'}], [{'id': 'x', 'value': 'a', 'parentId': 'missing'}]):
            with self.assertRaises(ApiError):
                Catalog(tags)


class PerformanceTests(unittest.TestCase):
    def test_200k_and_shrinking_queues(self):
        client = Fake((asset(f'{i:06}') for i in range(200_481)))
        rule = Rule('review', 'queue', visibility='archived', excludes_tags=('done',))
        config = Config('http://example.test', (rule,))
        with tempfile.TemporaryDirectory() as directory:
            engine = Engine(config, client, directory)
            start = time.monotonic()
            full = engine.cycle()[0]
            self.assertEqual((full.mode, full.added, full.errors), ('full', 200_481, 0))
            measurements = [{'phase': 'initial full', 'requests': full.requests, 'seconds': round(time.monotonic() - start, 3)}]
            for count in (200_481, 100_000, 10_000, 1000, 500, 50, 0):
                client.members['queue'] = set(sorted(client.assets, reverse=True)[:count])
                # The rest have been reviewed; no need to scan them to reach queue.
                client.members['done'] = set(client.assets) - client.members['queue']
                before = len(client.searches)
                result = engine.cycle()[0]
                self.assertEqual((result.mode, result.review_evaluated, result.added, result.removed),
                                 ('optimized', min(count, 1000), 0, 0))
                self.assertLessEqual(result.requests, 4)
                returned = sum(n for _, _, n in client.searches[before:])
                self.assertLessEqual(returned, min(count, 1000))
                measurements.append({'remaining': count, 'evaluated': result.review_evaluated,
                                     'requests': result.requests, 'seconds': result.duration})
            # Out-of-order exclusion changes are caught by an exact intersection.
            client.members['queue'] = set(client.assets)
            client.members['done'] = {'000000'}
            result = engine.cycle()[0]
            self.assertEqual(result.removed, 1)
            self.assertNotIn('000000', client.members['queue'])
            print('\nSIMULATED BENCHMARK ' + json.dumps(measurements))


class NativeHierarchyTests(unittest.TestCase):
    def setUp(self):
        self.client = Fake([asset('parent'), asset('child'), asset('both'), asset('none')],
                           tags=('something', 'something/child', 'queue'))
        self.client.members['something'] = {'parent', 'both'}
        self.client.members['something/child'] = {'child', 'both'}

    def query(self, **kw):
        return RuleQuery(Rule('r', 'queue', **kw), Catalog(self.client.tags()))

    def test_exact_parent_with_parent_and_child_assignments(self):
        query = self.query(has_tags=('something',))
        self.assertTrue(query.local_tags)
        self.assertEqual(set(query.qualifying(self.client)), {'parent', 'both'})
        self.assertEqual(set(self.query(excludes_tags=('something',)).qualifying(self.client)), {'child', 'none'})
        self.assertEqual(set(self.query(has_tags=('something/*',)).qualifying(self.client)), {'child', 'both'})

    def test_exact_destination_does_not_confuse_child_association(self):
        self.client.catalog.append({'id': 'queue/child', 'value': 'queue/child'})
        self.client.members['queue/child'] = {'child'}
        self.client.members['queue'] = {'parent'}
        query = self.query()
        self.assertTrue(query.local_tags)
        self.assertEqual(set(query.qualifying(self.client)), {'child', 'both', 'none'})
        self.assertFalse(query.invalid(self.client))
        query = self.query(has_tags=('something',))
        self.client.members['queue'].add('none')
        self.assertEqual(set(query.invalid(self.client)), {'none'})

    def test_no_tag_ignores_destination_with_ancestor(self):
        self.client.catalog = [{'id': 'queue', 'value': 'queue'}, {'id': 'queue/child', 'value': 'queue/child'}]
        self.client.members.clear()
        self.client.members['queue/child'] = {'none'}
        query = RuleQuery(Rule('r', 'queue/child', tagged=False), Catalog(self.client.tags()))
        self.assertNotIn('none', query.invalid(self.client))

    def test_missing_authoritative_tags_fails_safely(self):
        self.client.get_asset = lambda i: asset(i)
        with self.assertRaises(ApiError):
            self.query(has_tags=('something',)).qualifying(self.client)

    def test_fallback_routine_bounds_and_full_coverage(self):
        client = Fake((asset(f'{i:05}') for i in range(2500)), tags=('queue', 'parent', 'parent/child'))
        rule = Rule('r', 'queue', excludes_tags=('parent',))
        with tempfile.TemporaryDirectory() as directory:
            engine = Engine(Config('http://example.test', (rule,)), client, directory)
            full = engine.cycle()[0]
            self.assertEqual(full.added, 2500)
            client.members['parent'] = {'00000'} # old item outside first 1000
            routine = engine.cycle()[0]
            self.assertTrue(routine.discovery_bounded)
            self.assertEqual(routine.review_evaluated, 1000)
            self.assertEqual(routine.removed, 0)
            self.assertEqual(engine.cycle(full=True)[0].removed, 1)

    def test_paired_parent_and_descendant_exclusion_uses_bulk_search(self):
        query = self.query(excludes_tags=('something', 'something/*'))
        self.assertFalse(query.local_tags)
        self.client.get_asset = lambda _: self.fail('Paired subtree exclusion must not fetch individual assets')
        self.assertEqual(set(query.qualifying(self.client)), {'none'})
        query = self.query(has_any_tags=('something', 'something/*'))
        self.assertFalse(query.local_tags)
        self.assertEqual(set(query.qualifying(self.client)), {'parent', 'child', 'both'})
