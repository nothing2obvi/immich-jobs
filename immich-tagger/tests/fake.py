"""In-memory server double. It intentionally omits tags in search responses."""
from copy import deepcopy
from collections import defaultdict
import math

from immich_tagger.api import ApiError


def asset(i='a', **overrides):
    return {'id': str(i), 'ownerId': 'owner', 'visibility': 'archive',
            'isTrashed': False, 'isOffline': False, 'isFavorite': False,
            'libraryId': None, 'type': 'IMAGE', 'fileCreatedAt': str(i),
            **overrides}


def tag(value):
    return {'id': value, 'value': value, 'name': value.split('/')[-1]}


class Fake:
    def __init__(self, assets=(), tags=('queue', 'done', 'other')):
        self.assets = {a['id']: dict(a) for a in assets}
        self.catalog = [tag(t) for t in tags]
        self.members = defaultdict(set)
        self.owner = 'owner'
        self.requests = 0
        self.searches = []
        self.writes = []
        self.fail_search = None
        self.fail_ids = set()
        self.before_mutate = None
        self.scalars = defaultdict(lambda: defaultdict(set))
        for a in self.assets.values():
            self.index(a)

    def index(self, a):
        for field in ('visibility', 'isFavorite', 'type', 'libraryId'):
            self.scalars[field][a[field]].add(a['id'])
        self.scalars['trashedAt'][True if a['isTrashed'] else None].add(a['id'])

    def tags(self):
        self.requests += 1
        return deepcopy(self.catalog)

    def create_tag(self, name, parent=None):
        self.requests += 1
        value = (parent + '/' if parent else '') + name
        t = tag(value)
        self.catalog.append(t)
        self.writes.append(('create', value))
        return t

    def _match(self, filters, universe):
        id_branches = filters.get('or', [])
        only_ids = bool(id_branches) and all(set(b) == {'id'} and set(b['id']) == {'eq'} for b in id_branches)
        result = ({b['id']['eq'] for b in id_branches} & universe) if only_ids else set(universe)
        for field, ops in filters.items():
            if field == 'or':
                if only_ids:
                    continue
                result &= set().union(*(self._match(branch, result) for branch in ops))
                continue
            if field == 'tagIds':
                for op, values in ops.items():
                    sets = [set().union(*(ids for path, ids in self.members.items() if path == v or path.startswith(v + '/'))) for v in values]
                    if op == 'all':
                        for ids in sets:
                            result &= ids
                    elif op == 'any':
                        result &= set().union(*sets)
                    elif op == 'none':
                        result -= set().union(*sets)
                continue
            for op, value in ops.items():
                if field == 'id':
                    ids = {value} & universe
                else:
                    ids = self.scalars[field][value] if op not in ('in', 'notIn') else set().union(*(self.scalars[field][v] for v in value))
                if op in ('eq', 'in'):
                    result &= ids
                elif op in ('ne', 'notIn'):
                    result -= ids
        return result

    def search(self, filters, limit=None):
        if self.fail_search and self.fail_search(filters):
            self.requests += 1
            raise ApiError('simulated incomplete retrieval')
        matched = self._match(filters, self.assets.keys())
        ordered = sorted(matched, reverse=True)
        if limit is not None:
            ordered = ordered[:limit]
        self.requests += max(1, math.ceil(len(ordered) / 1000))
        self.searches.append((deepcopy(filters), limit, len(ordered)))
        return [dict(self.assets[i]) for i in ordered]

    def get_asset(self, asset_id):
        self.requests += 1
        a = dict(self.assets[asset_id])
        a['tags'] = [tag(t) for t, ids in self.members.items() if asset_id in ids]
        return a

    def mutate(self, tag_id, ids, add):
        self.requests += 1
        if self.before_mutate:
            self.before_mutate()
        self.writes.append(('add' if add else 'remove', tag_id, tuple(ids)))
        good = set(ids) - self.fail_ids
        if add:
            self.members[tag_id] |= good
        else:
            self.members[tag_id] -= good
        return len(good), set(ids) & self.fail_ids
