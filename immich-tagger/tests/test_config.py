import tempfile
from pathlib import Path
import unittest

from immich_tagger.config import ConfigError, load, path_matches


class ConfigTests(unittest.TestCase):
    def config(self, rules='  - name: review\n    apply_tag: queue\n', extra=''):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'config.yaml'
            p.write_text('immich:\n  url: http://example.test:2283\n' + extra + 'rules:\n' + rules)
            return load(p)

    def test_defaults_and_intervals(self):
        self.assertEqual(self.config().interval, 60)
        for interval in (30, 60, 300, 3600):
            self.assertEqual(self.config(extra=f'interval: {interval}\n').interval, interval)
        for bad in ('0', '-1', '1.5', 'true', '"60"'):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                self.config(extra=f'interval: {bad}\n')

    def test_strict_fields_types_and_duplicates(self):
        for extra in ('interval: 1\ninterval: 2\n', 'surprise: 1\n', 'dry_run: nope\n',
                      'optimization:\n  review_batch_size: 0\n', 'optimization:\n  full_scan_interval: false\n'):
            with self.subTest(extra=extra), self.assertRaises(ConfigError):
                self.config(extra=extra)
        for field in ('enabled: "false"', 'has_tags: word', 'visibility: hidden', 'type: audio', 'tagged: null'):
            with self.subTest(field=field), self.assertRaises(ConfigError):
                self.config('  - name: a\n    apply_tag: q\n    ' + field + '\n')

    def test_duplicate_rule_and_destination(self):
        for second in ('  - name: a\n    apply_tag: b\n', '  - name: b\n    apply_tag: q\n'):
            with self.assertRaises(ConfigError):
                self.config('  - name: a\n    apply_tag: q\n' + second)

    def test_self_and_cycles(self):
        for pattern in ('q', 'parent/*'):
            destination = 'q' if pattern == 'q' else 'parent/q'
            with self.assertRaises(ConfigError):
                self.config(f'  - name: a\n    apply_tag: {destination}\n    excludes_tags: [{pattern}]\n')
        with self.assertRaises(ConfigError):
            self.config('  - name: a\n    apply_tag: a\n    has_tags: [b]\n  - name: b\n    apply_tag: b\n    has_tags: [a]\n')

    def test_topological_order_disabled_conflicts(self):
        c = self.config('  - name: child\n    apply_tag: child\n    has_tags: [parent]\n  - name: parent\n    apply_tag: parent\n  - name: disabled\n    enabled: false\n    apply_tag: parent\n')
        self.assertEqual([r.name for r in c.rules], ['parent', 'child', 'disabled'])

    def test_tag_path_boundaries(self):
        self.assertTrue(path_matches('something/*', 'something/one/two'))
        self.assertFalse(path_matches('something/*', 'something'))
        self.assertFalse(path_matches('something', 'something/one'))
        self.assertFalse(path_matches('something/*', 'online-something/one'))

    def test_tagged_conditions_depend_on_other_destinations(self):
        with self.assertRaises(ConfigError):
            self.config('  - name: a\n    apply_tag: a\n    tagged: false\n  - name: b\n    apply_tag: b\n    has_tags: [a]\n')
