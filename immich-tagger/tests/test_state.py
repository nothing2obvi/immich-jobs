import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from immich_tagger.state import State


class StateTests(unittest.TestCase):
    def test_atomic_replace_and_invalid_state(self):
        with tempfile.TemporaryDirectory() as directory:
            state = State(directory)
            state.rules = {'review': {'fingerprint': 'config', 'last_full': 10}}
            state.save()
            self.assertEqual(State(directory).rules, state.rules)
            before = state.path.read_bytes()
            state.rules['review']['last_full'] = 20
            with patch('immich_tagger.state.os.replace', side_effect=OSError('disk error')):
                with self.assertRaises(OSError):
                    state.save()
            self.assertEqual(state.path.read_bytes(), before)
            self.assertFalse(list(Path(directory).glob('.state-*')))
            for content in ('garbage', '{}', '{"version": 2, "rules": {}}',
                            '{"version":1,"rules":{"r":{"fingerprint":"x","last_full":NaN}}}',
                            '{"version":1,"rules":{"r":{"fingerprint":"x","last_full":true}}}'):
                state.path.write_text(content)
                self.assertEqual(State(directory).rules, {})
