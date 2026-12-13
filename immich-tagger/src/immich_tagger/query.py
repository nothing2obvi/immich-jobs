"""Compile simple rules into supported Immich 3.x structured searches.

Search results omit tag associations. Query the server for tag membership; never
mistake absent response metadata for an untagged asset.
"""
from __future__ import annotations

from copy import deepcopy

from .api import ApiError
from .config import path_matches


class Catalog:
    def __init__(self, tags):
        self.by_path = {}
        self.by_id = {}
        for tag in tags:
            if not isinstance(tag, dict) or not all(isinstance(tag.get(k), str) and tag[k] for k in ('id', 'value')):
                raise ApiError('Tag catalog has incomplete IDs or hierarchical paths')
            if tag['value'] in self.by_path or tag['id'] in self.by_id:
                raise ApiError('Ambiguous tag catalog')
            self.by_path[tag['value']] = tag
            self.by_id[tag['id']] = tag
        for tag in tags:
            parent = tag.get('parentId')
            if parent and (parent not in self.by_id or not tag['value'].startswith(self.by_id[parent]['value'] + '/')):
                raise ApiError('Invalid hierarchical tag relationships')

    def resolve(self, pattern):
        return {t['id'] for path, t in self.by_path.items() if path_matches(pattern, path)}

    def destination(self, path):
        tag = self.by_path.get(path)
        return tag['id'] if tag else None

    def ensure(self, client, path):
        parent = None
        parts = path.split('/')
        for index, name in enumerate(parts):
            value = '/'.join(parts[:index + 1])
            tag = self.by_path.get(value)
            if tag is None:
                tag = client.create_tag(name, parent)
                if not isinstance(tag, dict) or tag.get('value') != value or not tag.get('id'):
                    raise ApiError('Destination creation returned an invalid tag')
                self.by_path[value] = tag
                self.by_id[tag['id']] = tag
            parent = tag['id']
        return parent


def combine(*filters):
    """AND flat fields; search API supports all/any/none in the same tag field."""
    result = {}
    for f in filters:
        for field, value in f.items():
            if field not in result:
                result[field] = deepcopy(value)
            elif isinstance(value, dict):
                for op, operand in value.items():
                    if op in result[field] and result[field][op] != operand:
                        if op in ('all', 'none'):
                            result[field][op] = sorted(set(result[field][op]) | set(operand))
                        else:
                            raise ApiError(f'Cannot combine incompatible query predicates for {field}.{op}')
                    else:
                        result[field][op] = deepcopy(operand)
            else:
                raise ApiError('Cannot combine multiple OR query groups')
    return result


def chunks(values, size=100):
    values = list(values)
    for start in range(0, len(values), size):
        yield values[start:start + size]


def id_filter(ids):
    return {'or': [{'id': {'eq': i}} for i in ids]}


def safe(asset, owner):
    # These fields are mandatory on the verified AssetResponseDto. Unknown is
    # an error, never a nonmatch that could trigger a removal.
    if not all(k in asset for k in ('id', 'ownerId', 'visibility', 'isTrashed')):
        raise ApiError('Cannot reliably determine asset ownership, visibility or trash status')
    if not isinstance(asset['ownerId'], str) or type(asset['isTrashed']) is not bool:
        raise ApiError('Invalid asset safety metadata')
    return (asset['ownerId'] == owner and asset['visibility'] in ('archive', 'timeline')
            and asset['isTrashed'] is False and not asset.get('isLocked', False)
            and not asset.get('isHidden', False) and not asset.get('isPartner', False)
            and not asset.get('isOffline', False))


class RuleQuery:
    def __init__(self, rule, catalog):
        self.rule = rule
        self.catalog = catalog
        nonleaves = {p for p in catalog.by_path if any(q.startswith(p + '/') for q in catalog.by_path)}
        def needs_exact(patterns, all_required=False):
            for p in patterns:
                if p not in nonleaves:
                    continue
                # In an OR/exclusion list, parent + parent/* is exactly the
                # native subtree predicate. Do not hydrate the whole subtree.
                covered = not all_required and (p + '/*' in patterns or any(
                    q.endswith('/*') and path_matches(q, p) for q in patterns))
                if not covered:
                    return True
            return False

        self.local_tags = (rule.apply_tag in nonleaves or needs_exact(rule.has_tags, all_required=True)
                           or needs_exact(rule.has_any_tags) or needs_exact(rule.excludes_tags)
                           or (rule.tagged is not None and bool(nonleaves)))
        self.destination = catalog.destination(rule.apply_tag)
        self.safety = {'visibility': {'in': ['archive', 'timeline']}, 'trashedAt': {'eq': None}}
        self.conditions = []  # (positive clause, exact negation)
        if rule.visibility != 'all':
            value = 'archive' if rule.visibility == 'archived' else 'timeline'
            self.conditions.append(({'visibility': {'eq': value}}, {'visibility': {'ne': value}}))
        if rule.type:
            value = rule.type.upper()
            self.conditions.append(({'type': {'eq': value}}, {'type': {'ne': value}}))
        if rule.favorite is not None:
            self.conditions.append(({'isFavorite': {'eq': rule.favorite}}, {'isFavorite': {'eq': not rule.favorite}}))
        if rule.external is not None:
            # Owned external library assets have a non-null libraryId.
            self.conditions.append(({'libraryId': {'ne' if rule.external else 'eq': None}},
                                    {'libraryId': {'eq' if rule.external else 'ne': None}}))
        groups = [catalog.resolve(p) for p in rule.has_tags]
        if rule.has_any_tags:
            groups.append(set().union(*(catalog.resolve(p) for p in rule.has_any_tags)))
        self.impossible = any(not group for group in groups)
        if rule.tagged is not None:
            other = set(catalog.by_id) - ({self.destination} if self.destination else set())
            if rule.tagged:
                self.impossible |= not other
                groups.append(other)
            elif other:
                self.conditions.append(({'tagIds': {'none': sorted(other)}}, {'tagIds': {'any': sorted(other)}}))
        excluded = set().union(*(catalog.resolve(p) for p in rule.excludes_tags))
        if excluded:
            self.conditions.append(({'tagIds': {'none': sorted(excluded)}}, {'tagIds': {'any': sorted(excluded)}}))
        singletons = set().union(*(g for g in groups if len(g) == 1))
        if singletons:
            self.conditions.append(({'tagIds': {'all': sorted(singletons)}}, {'tagIds': {'none': sorted(singletons)}}))
        multiple = [g for g in groups if len(g) > 1]
        # Only one any-group fits in the root. Additional groups are evaluated
        # by batched ID intersection; routine discovery is bounded in that case.
        self.extra_groups = multiple[1:]
        if multiple:
            self.conditions.append(({'tagIds': {'any': sorted(multiple[0])}}, {'tagIds': {'none': sorted(multiple[0])}}))
        self.primary = combine(self.safety, *(p for p, _ in self.conditions))
        if self.local_tags:
            self.primary = deepcopy(self.primary)
            # Native parent queries overmatch descendants. Positive predicates
            # remain safe supersets; negative tag predicates must be local.
            if 'tagIds' in self.primary:
                self.primary['tagIds'].pop('none', None)
                if not self.primary['tagIds']:
                    del self.primary['tagIds']
        self.violations = [n for _, n in self.conditions]
        self.violations.extend({'tagIds': {'none': sorted(g)}} for g in self.extra_groups)

    def _search(self, client, filters, limit=None):
        retrieve = getattr(client, 'iter_search', client.search)
        return {a['id']: None for a in retrieve(filters, limit=limit) if safe(a, client.owner)}

    def qualifying(self, client, *, limit=None, ids=None):
        if self.impossible or ids == []:
            return {}
        destination_leaf = self.destination and not any(p.startswith(self.rule.apply_tag + '/') for p in self.catalog.by_path)
        extra = {'tagIds': {'none': [self.destination]}} if destination_leaf else {}
        filters = combine(self.primary, extra, id_filter(ids) if ids is not None else {})
        matches = self._search(client, filters, limit)
        if self.local_tags:
            return self._local(client, matches, matching=True)
        for group in self.extra_groups:
            keep = set()
            for batch in chunks(matches):
                current = self._search(client, combine(self.safety, {'tagIds': {'any': sorted(group)}}, id_filter(batch)))
                keep.update(current)
            matches = {i: a for i, a in matches.items() if i in keep}
        return matches

    def destination_assets(self, client, limit=None):
        if not self.destination:
            return {}
        return self._search(client, combine(self.safety, {'tagIds': {'all': [self.destination]}}), limit)

    def invalid(self, client, ids=None):
        if not self.destination or ids == []:
            return {}
        base = combine(self.safety, {'tagIds': {'all': [self.destination]}})
        if self.local_tags:
            assets = self._search(client, combine(base, id_filter(ids) if ids is not None else {}))
            return self._local(client, assets, matching=False)
        if self.impossible:
            return self._search(client, combine(base, id_filter(ids) if ids is not None else {}))
        if not self.violations:
            return {}
        if ids is None:
            return self._search(client, combine(base, {'or': self.violations}))
        # Keep the ID OR separate from the rule's violation OR. Query one flat
        # violation at a time; this is batched, never one request per asset.
        result = {}
        for violation in self.violations:
            result.update(self._search(client, combine(base, violation, id_filter(ids))))
        return result


    def _local(self, client, assets, matching):
        result = {}
        for asset_id in assets:
            asset = client.get_asset(asset_id)
            if not isinstance(asset, dict) or asset.get('id') != asset_id:
                raise ApiError('Incomplete asset association response')
            if not safe(asset, client.owner):
                continue
            tags = asset.get('tags')
            if not isinstance(tags, list) or any(not isinstance(t, dict) or not isinstance(t.get('id'), str) for t in tags):
                raise ApiError('Exact hierarchical matching requires authoritative asset tags')
            tag_ids = {t['id'] for t in tags}
            if not tag_ids <= self.catalog.by_id.keys():
                raise ApiError('Tag catalog changed during retrieval; retry next cycle')
            present = self.destination in tag_ids
            matches = self._matches_local(asset, tag_ids - ({self.destination} if self.destination else set()))
            if (matching and matches and not present) or (not matching and present and not matches):
                result[asset_id] = None
        return result

    def _matches_local(self, asset, tag_ids):
        rule = self.rule
        if rule.visibility != 'all' and asset['visibility'] != ('archive' if rule.visibility == 'archived' else 'timeline'):
            return False
        for key, expected in (('type', rule.type.upper() if rule.type else None), ('isFavorite', rule.favorite)):
            if expected is not None:
                if key not in asset:
                    raise ApiError('Missing rule metadata in asset response')
                if asset[key] != expected:
                    return False
        if rule.external is not None:
            if 'libraryId' not in asset:
                raise ApiError('Cannot determine external library membership')
            if (asset['libraryId'] is not None) != rule.external:
                return False
        if rule.tagged is not None and bool(tag_ids) != rule.tagged:
            return False
        if any(not (tag_ids & self.catalog.resolve(p)) for p in rule.has_tags):
            return False
        if rule.has_any_tags and not any(tag_ids & self.catalog.resolve(p) for p in rule.has_any_tags):
            return False
        return not any(tag_ids & self.catalog.resolve(p) for p in rule.excludes_tags)
