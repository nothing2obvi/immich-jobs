"""Strict configuration loading and rule dependency ordering."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

import yaml


class ConfigError(ValueError):
    pass


class UniqueLoader(yaml.SafeLoader):
    pass


def _mapping(loader, node):
    result = {}
    for key, value in node.value:
        key = loader.construct_object(key)
        if key in result:
            raise ConfigError(f"Duplicate YAML key: {key}")
        result[key] = loader.construct_object(value)
    return result


UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def mapping(value, allowed, label):
    if not isinstance(value, dict) or any(not isinstance(k, str) for k in value):
        raise ConfigError(f"{label} must be a mapping")
    unknown = value.keys() - set(allowed)
    if unknown:
        raise ConfigError(f"Unknown {label} fields: {', '.join(sorted(unknown))}")
    return value


def positive(value, label):
    if type(value) is not int or value <= 0:
        raise ConfigError(f"{label} must be a positive integer")
    return value


def boolean(value, label):
    if type(value) is not bool:
        raise ConfigError(f"{label} must be true or false")
    return value


def tag_path(value, pattern=False):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ConfigError("Tag paths must be nonempty strings without surrounding whitespace")
    path = value[:-2] if pattern and value.endswith('/*') else value
    if '*' in path or any(not p.strip() or p != p.strip() for p in path.split('/')):
        raise ConfigError(f"Invalid tag path: {value}")
    return value


def path_matches(pattern, path):
    return path.startswith(pattern[:-1]) if pattern.endswith('/*') else pattern == path


@dataclass(frozen=True)
class Rule:
    name: str
    apply_tag: str
    enabled: bool = True
    sync: bool = True
    visibility: str = 'all'
    type: str | None = None
    favorite: bool | None = None
    external: bool | None = None
    tagged: bool | None = None
    has_tags: tuple[str, ...] = ()
    has_any_tags: tuple[str, ...] = ()
    excludes_tags: tuple[str, ...] = ()

    def fingerprint(self, url, owner):
        payload = {'rule': asdict(self), 'url': url, 'owner': owner, 'engine': 1}
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Config:
    url: str
    rules: tuple[Rule, ...]
    interval: int = 60
    dry_run: bool = False
    optimized: bool = True
    review_batch_size: int = 1000
    full_scan_interval: int = 86400


def load(path):
    try:
        raw = yaml.load(Path(path).read_text(), Loader=UniqueLoader)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError('Cannot read configuration or invalid YAML') from exc
    raw = mapping(raw, ['immich', 'interval', 'dry_run', 'optimization', 'rules'], 'configuration')
    immich = mapping(raw.get('immich'), ['url'], 'immich')
    url = immich.get('url')
    if not isinstance(url, str):
        raise ConfigError('immich.url is required')
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ConfigError('immich.url must be an HTTP(S) URL without credentials, query or fragment')
    url = url.rstrip('/')
    if url.endswith('/api'):
        url = url[:-4]
    opt = mapping(raw.get('optimization', {}), ['enabled', 'review_batch_size', 'full_scan_interval'], 'optimization')
    rules = raw.get('rules')
    if not isinstance(rules, list) or not rules:
        raise ConfigError('rules must be a nonempty list')
    parsed = []
    for r in rules:
        r = dict(mapping(r, Rule.__dataclass_fields__, 'rule'))
        if not isinstance(r.get('name'), str) or not r['name'].strip() or '\n' in r['name']:
            raise ConfigError('Every rule needs a nonempty single-line name')
        r['apply_tag'] = tag_path(r.get('apply_tag'))
        for k in ('enabled', 'sync', 'favorite', 'external', 'tagged'):
            if k in r:
                boolean(r[k], k)
        if r.get('visibility', 'all') not in ('archived', 'timeline', 'all'):
            raise ConfigError('visibility must be archived, timeline, or all (safe states only)')
        if 'type' in r and r['type'] not in ('image', 'video'):
            raise ConfigError('type must be image or video')
        for k in ('has_tags', 'has_any_tags', 'excludes_tags'):
            values = r.get(k, [])
            if not isinstance(values, list):
                raise ConfigError(f'{k} must be a list of tag paths')
            r[k] = tuple(dict.fromkeys(tag_path(t, pattern=True) for t in values))
        rule = Rule(**r)
        if rule.tagged is False and (rule.has_tags or rule.has_any_tags):
            raise ConfigError(f'{rule.name}: tagged: false conflicts with required tags')
        parsed.append(rule)
    if len({r.name for r in parsed}) != len(parsed):
        raise ConfigError('Rule names must be unique')
    enabled = [r for r in parsed if r.enabled]
    if len({r.apply_tag for r in enabled}) != len(enabled):
        raise ConfigError('Enabled rules cannot share a destination tag')
    # Tag-presence conditions depend on every other destination. Ignore a rule's
    # own destination for tagged:true/false to prevent self-induced oscillation.
    deps = {}
    for r in enabled:
        patterns = r.has_tags + r.has_any_tags + r.excludes_tags
        if any(path_matches(p, r.apply_tag) for p in patterns):
            raise ConfigError(f'{r.name}: self-referential destination filter')
        deps[r.name] = {other.name for other in enabled if other != r and (
            r.tagged is not None or any(path_matches(p, other.apply_tag) for p in patterns))}
    ordered, visiting, visited = [], set(), set()
    by_name = {r.name: r for r in enabled}

    def visit(name):
        if name in visiting:
            raise ConfigError('Cyclic rule dependencies')
        if name in visited:
            return
        visiting.add(name)
        for dep in sorted(deps[name]):
            visit(dep)
        visiting.remove(name)
        visited.add(name)
        ordered.append(by_name[name])

    for r in enabled:
        visit(r.name)
    ordered.extend(r for r in parsed if not r.enabled)
    return Config(url, tuple(ordered),
                  positive(raw.get('interval', 60), 'interval'),
                  boolean(raw.get('dry_run', False), 'dry_run'),
                  boolean(opt.get('enabled', True), 'optimization.enabled'),
                  positive(opt.get('review_batch_size', 1000), 'review_batch_size'),
                  positive(opt.get('full_scan_interval', 86400), 'full_scan_interval'))
