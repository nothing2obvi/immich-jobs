import hashlib
import json
import os
import tempfile
from pathlib import Path

from app.client import ApiError
from app.config import ConfigError, uuid_field


def job_key(base_url, job):
    value = [base_url, job.source_user_id, job.type, job.role, sorted(job.recipients)]
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


class StateStore:
    def __init__(self, path):
        self.path = Path(path)
        self.applied = {}
        self.preview = {}
        try:
            raw = json.loads(self.path.read_text())
            if not isinstance(raw, dict) or raw.get("version") != 1 or not isinstance(raw.get("jobs"), dict):
                raise ValueError
            for key, values in raw["jobs"].items():
                if not isinstance(key, str) or not isinstance(values, list):
                    raise ValueError
                self.applied[key] = {uuid_field(value, "state person ID") for value in values}
        except FileNotFoundError:
            pass
        except (ValueError, RecursionError, UnicodeError):
            raise ConfigError("Polling state is invalid; restore it or delete state.json to perform a full resync") from None
        except OSError:
            raise ConfigError("Cannot read polling state; check the data volume permissions") from None

    def get(self, key, *, dry_run):
        return (self.preview if dry_run else self.applied).get(key)

    def record(self, key, ids, *, dry_run):
        if dry_run:
            self.preview[key] = set(ids)
            return
        updated = {**self.applied, key: set(ids)}
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as stream:
                temporary = stream.name
                json.dump({"version": 1, "jobs": {key: sorted(value) for key, value in updated.items()}}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except OSError:
            raise ApiError("Cannot save polling state; check the data volume permissions; sharing will be retried") from None
        finally:
            if temporary and os.path.exists(temporary):
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
        self.applied = updated
