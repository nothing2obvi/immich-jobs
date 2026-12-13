"""Small, strict configuration loader. Secrets are read only from the environment."""

import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class User:
    name: str
    api_key_env: str
    api_key: str = field(repr=False)


@dataclass(frozen=True)
class Config:
    url: str
    users: tuple[User, ...]
    run_on_startup: bool = True
    interval_minutes: float = 1
    timezone: str = "America/Phoenix"
    tag: str = "unarchived"
    dry_run: bool = False
    page_size: int = 250
    batch_size: int = 50
    timeout_seconds: float = 30
    retries: int = 3


def load_config(path: str) -> Config:
    try:
        raw = yaml.safe_load(Path(path).read_text())
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ConfigError("Unable to read YAML configuration") from None

    def mapping(value, allowed, label):
        if not isinstance(value, dict) or set(value) - set(allowed):
            raise ConfigError(f"Invalid or unknown fields in {label}")
        return value

    def string(value, label):
        if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
            raise ConfigError(f"{label} must be a nonempty single-line string")
        return value

    def boolean(value, label):
        if type(value) is not bool:
            raise ConfigError(f"{label} must be a YAML boolean")
        return value

    def number(value, low, high, label, integer=False):
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
            raise ConfigError(f"{label} is outside its supported range")
        if integer and type(value) is not int:
            raise ConfigError(f"{label} must be an integer")
        return value

    raw = mapping(raw, ["immich", "schedule", "defaults", "users", "api"], "configuration")
    immich = mapping(raw.get("immich"), ["url"], "immich")
    schedule = mapping(raw.get("schedule", {}), ["run_on_startup", "interval_minutes", "timezone"], "schedule")
    defaults = mapping(raw.get("defaults", {}), ["tag", "dry_run"], "defaults")
    api = mapping(raw.get("api", {}), ["page_size", "batch_size", "timeout_seconds", "retries"], "api")
    url = string(immich.get("url"), "immich.url").rstrip("/")
    try:
        parsed = urlsplit(url)
        valid = parsed.scheme in ("http", "https") and parsed.hostname and parsed.port != 0
        valid = valid and not (parsed.username or parsed.password or parsed.query or parsed.fragment)
    except ValueError:
        valid = False
    if not valid:
        raise ConfigError("immich.url must be an HTTP(S) URL without credentials, query, or fragment")
    if not parsed.path.endswith("/api"):
        url += "/api"
    tz = string(schedule.get("timezone", "America/Phoenix"), "schedule.timezone")
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError("Unknown schedule.timezone") from None
    entries = raw.get("users")
    if not isinstance(entries, list) or not entries:
        raise ConfigError("users must be a nonempty list")
    users = []
    for entry in entries:
        entry = mapping(entry, ["name", "api_key_env"], "users entry")
        name = string(entry.get("name"), "users.name")
        env = string(entry.get("api_key_env"), "users.api_key_env")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", env):
            raise ConfigError("Invalid API key environment variable name")
        key = os.environ.get(env, "")
        if not key or any(ord(c) < 33 or ord(c) > 126 for c in key):
            raise ConfigError(f"Missing or invalid API key environment variable: {env}")
        if any(u.name == name or u.api_key_env == env or u.api_key == key for u in users):
            raise ConfigError("Duplicate user name, API key, or API key environment variable")
        users.append(User(name, env, key))
    return Config(
        url=url, users=tuple(users), timezone=tz,
        run_on_startup=boolean(schedule.get("run_on_startup", True), "schedule.run_on_startup"),
        interval_minutes=number(schedule.get("interval_minutes", 1), 0.01, 525600, "schedule.interval_minutes"),
        tag=string(defaults.get("tag", "unarchived"), "defaults.tag"),
        dry_run=boolean(defaults.get("dry_run", False), "defaults.dry_run"),
        page_size=number(api.get("page_size", 250), 1, 1000, "api.page_size", True),
        batch_size=number(api.get("batch_size", 50), 1, 1000, "api.batch_size", True),
        timeout_seconds=number(api.get("timeout_seconds", 30), 1, 300, "api.timeout_seconds"),
        retries=number(api.get("retries", 3), 0, 10, "api.retries", True),
    )
