import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from croniter import CroniterError, croniter


class ConfigError(ValueError):
    pass


class UniqueKeyLoader(yaml.SafeLoader):
    pass


def unique_mapping(loader, node):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node)
        if not isinstance(key, str) or key in result:
            raise ConfigError("YAML mappings must use unique string keys")
        result[key] = loader.construct_object(value_node)
    return result


UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)


@dataclass(frozen=True)
class Job:
    name: str
    source_user_id: str
    api_key_env: str
    recipients: tuple[str, ...]
    type: str = "everyone"
    role: str = "admin"
    enabled: bool = True

    def payload(self):
        return {"type": self.type, "role": self.role, "sharedWithIds": list(self.recipients)}


@dataclass(frozen=True)
class Config:
    jobs: tuple[Job, ...]
    run_on_startup: bool = True
    cron_enabled: bool = True
    cron: str = "0 * * * *"
    timezone: str = "UTC"
    polling_enabled: bool = True
    poll_interval_minutes: float = 5


def mapping(value, path, allowed):
    if not isinstance(value, dict):
        raise ConfigError(f"{path} must be a mapping")
    if set(value) - set(allowed):
        raise ConfigError(f"{path} contains unrecognized fields")
    return value


def text_field(value, path):
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise ConfigError(f"{path} must be a nonempty, single-line string")
    return value.strip()


def uuid_field(value, path):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", value
    ):
        raise ConfigError(f"{path} must be a UUID")
    parsed = UUID(value)
    if parsed.version not in range(1, 9) and parsed.int not in (0, (1 << 128) - 1):
        raise ConfigError(f"{path} must be a UUID")
    return str(parsed)


def choice(value, path, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ConfigError(f"{path} must be one of: {', '.join(allowed)}")
    return value


def boolean(value, path):
    if not isinstance(value, bool):
        raise ConfigError(f"{path} must be true or false")
    return value


def load_config(path):
    try:
        raw = yaml.load(Path(path).read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
    except (OSError, UnicodeError):
        raise ConfigError("Cannot read configuration file; check its path and permissions") from None
    except (yaml.YAMLError, RecursionError):
        raise ConfigError("Invalid YAML in configuration file") from None
    root = mapping(raw, "config", ("schedule", "polling", "defaults", "jobs"))
    schedule = mapping(root.get("schedule", {}), "schedule", ("run_on_startup", "cron_enabled", "cron", "timezone"))
    startup = boolean(schedule.get("run_on_startup", True), "schedule.run_on_startup")
    cron_enabled = boolean(schedule.get("cron_enabled", True), "schedule.cron_enabled")
    expression = text_field(schedule.get("cron", "0 * * * *"), "schedule.cron")
    timezone = text_field(schedule.get("timezone", "UTC"), "schedule.timezone")
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError("schedule.timezone must be a valid IANA timezone, such as UTC or America/Phoenix") from None
    try:
        if len(expression.split()) != 5:
            raise ValueError
        croniter(expression, datetime.now(zone), max_years_between_matches=50).get_next(float)
    except (CroniterError, ValueError, OverflowError):
        raise ConfigError("schedule.cron must be a valid five-field cron expression with a future occurrence") from None
    polling = mapping(root.get("polling", {}), "polling", ("enabled", "interval_minutes"))
    polling_enabled = boolean(polling.get("enabled", True), "polling.enabled")
    interval = polling.get("interval_minutes", 5)
    if (
        isinstance(interval, bool)
        or not isinstance(interval, (int, float))
        or not 0 < interval <= 525600
        or not math.isfinite(interval)
    ):
        raise ConfigError("polling.interval_minutes must be a number greater than 0 and at most 525600")
    defaults = mapping(root.get("defaults", {}), "defaults", ("type", "role"))
    default_type = choice(defaults.get("type", "everyone"), "defaults.type", ("everyone",))
    default_role = choice(defaults.get("role", "admin"), "defaults.role", ("read", "write", "admin"))
    raw_jobs = root.get("jobs")
    if not isinstance(raw_jobs, list) or not raw_jobs:
        raise ConfigError("jobs must be a nonempty list")
    jobs = []
    for index, item in enumerate(raw_jobs):
        path = f"jobs[{index}]"
        item = mapping(item, path, ("name", "source_user_id", "api_key_env", "recipients", "type", "role", "enabled"))
        name = text_field(item.get("name"), f"{path}.name")
        source = uuid_field(item.get("source_user_id"), f"{path}.source_user_id")
        key_env = text_field(item.get("api_key_env"), f"{path}.api_key_env")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_env):
            raise ConfigError(f"{path}.api_key_env must be an environment variable name")
        recipients = item.get("recipients")
        if not isinstance(recipients, list) or not recipients:
            raise ConfigError(f"{path}.recipients must be a nonempty list")
        recipients = tuple(dict.fromkeys(uuid_field(v, f"{path}.recipients") for v in recipients))
        if source in recipients:
            raise ConfigError(f"{path}: source user cannot be a recipient")
        jobs.append(Job(
            name, source, key_env, recipients,
            choice(item.get("type", default_type), f"{path}.type", ("everyone",)),
            choice(item.get("role", default_role), f"{path}.role", ("read", "write", "admin")),
            boolean(item.get("enabled", True), f"{path}.enabled"),
        ))
    assigned_roles = {}
    for job in jobs:
        if job.enabled:
            for recipient in job.recipients:
                pair = (job.source_user_id, recipient)
                if pair in assigned_roles and assigned_roles[pair] != job.role:
                    raise ConfigError("Enabled jobs assign conflicting roles to the same source/recipient pair")
                assigned_roles[pair] = job.role
    return Config(tuple(jobs), startup, cron_enabled, expression, timezone, polling_enabled, interval)


def api_base_url(value):
    try:
        parts = urlsplit(value.strip())
        port = parts.port
        if (
            parts.scheme not in ("http", "https") or not parts.hostname
            or not value.isascii()
            or parts.username is not None or parts.password is not None
            or parts.query or parts.fragment or any(c.isspace() for c in value)
            or (port is not None and port == 0)
        ):
            raise ValueError
        path = parts.path.rstrip("/")
        if not path.endswith("/api"):
            path += "/api"
        return urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    except (ValueError, AttributeError):
        raise ConfigError("IMMICH_URL must be an HTTP(S) URL without credentials, query, or fragment") from None


def env_boolean(value, name):
    if value.lower() not in ("true", "false"):
        raise ConfigError(f"{name} must be true or false")
    return value.lower() == "true"
