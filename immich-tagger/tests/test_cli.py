from dataclasses import replace
from unittest.mock import patch, MagicMock
import unittest

from immich_tagger.cli import main
from immich_tagger.config import Config, Rule
from immich_tagger.state import BusyError


class SchedulingTests(unittest.TestCase):
    def test_fixed_delay_after_long_cycles_and_busy_skip(self):
        config = Config('http://example.test', (Rule('r', 'queue'),), interval=30)
        events = []
        event = MagicMock()
        event.is_set.side_effect = [False, False, True]
        event.wait.side_effect = lambda seconds: events.append(('wait', seconds))
        engine = MagicMock()
        def cycle(**kw):
            events.append(('cycle',))
            if len(events) == 1:
                raise BusyError('busy')
            return []
        engine.cycle.side_effect = cycle
        with patch('immich_tagger.cli.load', return_value=config), patch('immich_tagger.cli.Client'), \
                patch('immich_tagger.cli.Engine', return_value=engine), patch('immich_tagger.cli.threading.Event', return_value=event), \
                patch('immich_tagger.cli.signal.signal'):
            self.assertEqual(main(['daemon']), 0)
        self.assertEqual(events, [('cycle',), ('wait', 30), ('cycle',), ('wait', 30)])

    def test_global_dry_run_cannot_be_disabled_by_cli(self):
        config = Config('http://example.test', (Rule('r', 'queue'),), dry_run=True)
        engine = MagicMock()
        engine.cycle.return_value = []
        with patch('immich_tagger.cli.load', return_value=config), patch('immich_tagger.cli.Client'), \
                patch('immich_tagger.cli.Engine', return_value=engine), patch('immich_tagger.cli.signal.signal'):
            self.assertEqual(main(['run', '--full']), 0)
        self.assertTrue(engine.cycle.call_args.kwargs['dry_run'])
