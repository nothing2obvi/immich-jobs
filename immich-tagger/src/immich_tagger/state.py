"""Small atomic state file and cross-process cycle lock."""
from contextlib import contextmanager
import fcntl
import json
import math
import os
from pathlib import Path
import tempfile


class BusyError(RuntimeError):
    pass


class State:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.path = self.directory / 'state.json'
        self.rules = {}
        try:
            raw = json.loads(self.path.read_text())
            if raw.get('version') != 1 or not isinstance(raw['rules'], dict):
                raise ValueError('invalid format')
            for entry in raw['rules'].values():
                timestamp = entry['last_full']
                if not isinstance(entry['fingerprint'], str) or type(timestamp) not in (int, float) or not math.isfinite(timestamp) or timestamp <= 0:
                    raise ValueError('invalid rule state')
            self.rules = raw['rules']
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # The authoritative state lives in Immich; safely rebuild the cache.
            self.rules = {}

    def save(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix='.state-', dir=self.directory)
        try:
            with os.fdopen(fd, 'w') as f:
                json.dump({'version': 1, 'rules': self.rules}, f, sort_keys=True, indent=2)
                f.write('\n')
                f.flush()
                os.fsync(f.fileno())
            os.replace(name, self.path)
            dir_fd = os.open(self.directory, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        finally:
            if os.path.exists(name):
                os.unlink(name)


@contextmanager
def cycle_lock(directory):
    Path(directory).mkdir(parents=True, exist_ok=True)
    with (Path(directory) / 'cycle.lock').open('a') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BusyError('Another cycle is running; retry after it finishes') from None
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
