"""Small stdlib HTTP client; no media or asset modification endpoints."""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import logging
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler


class ApiError(RuntimeError):
    pass


class NoRedirects(HTTPRedirectHandler):
    # Never forward credentials through a redirect, including same-host rewrites.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


READ_PERMISSIONS = {'asset.read', 'tag.read', 'user.read'}
WRITE_PERMISSIONS = {'asset.update', 'tag.create', 'tag.asset'}


class Client:
    def __init__(self, url, key, *, sleep=time.sleep, clock=time.monotonic):
        if not key.strip():
            raise ApiError('IMMICH_API_KEY is empty; enter it in the deployment .env')
        self.url = url + '/api'
        self.key = key.strip()
        self.requests = 0
        self.owner = None
        self.read_only = False
        self.sleep, self.clock = sleep, clock
        self.last_request = -1e10
        self.opener = build_opener(NoRedirects())

    def request(self, method, path, body=None):
        if self.read_only and not (method == 'GET' or (method == 'POST' and path == '/search/metadata')):
            raise ApiError('Dry-run transport refuses library mutations')
        # One request at a time, at most 10/s; honor Retry-After on throttling.
        for attempt in range(4):
            self.sleep(max(0, 0.1 - (self.clock() - self.last_request)))
            self.last_request = self.clock()
            self.requests += 1
            req = Request(self.url + path, method=method,
                          data=None if body is None else json.dumps(body).encode(),
                          headers={'x-api-key': self.key, 'Content-Type': 'application/json',
                                   'Accept': 'application/json', 'User-Agent': 'immich-tagger/0.1.0'})
            try:
                with self.opener.open(req, timeout=60) as response:
                    data = response.read()
                    return json.loads(data) if data else None
            except HTTPError as exc:
                exc.close()
                if exc.code in (401, 403):
                    raise ApiError(f'HTTP {exc.code} for {method} {path}: authentication or permission denied') from None
                if exc.code not in (429, 500, 502, 503, 504) or attempt == 3:
                    raise ApiError(f'HTTP {exc.code} for {method} {path}; check server version, permissions and connectivity') from None
                delay = 2 ** attempt
                retry = exc.headers.get('Retry-After')
                if retry:
                    try:
                        delay = max(delay, float(retry))
                    except ValueError:
                        try:
                            delay = max(delay, (parsedate_to_datetime(retry) - datetime.now(timezone.utc)).total_seconds())
                        except (ValueError, TypeError):
                            pass
                self.sleep(delay)
            except (URLError, TimeoutError, OSError):
                if attempt == 3:
                    raise ApiError(f'Connection failed for {method} {path} after retries') from None
                self.sleep(2 ** attempt)
            except (ValueError, UnicodeError):
                raise ApiError(f'Invalid JSON response for {method} {path}') from None
        raise ApiError('Request failed')

    def connect(self, dry_run=False):
        self.read_only = dry_run
        version = self.request('GET', '/server/version')
        if (not isinstance(version, dict) or type(version.get('major')) is not int
                or type(version.get('minor')) is not int
                or not ((version['major'] == 3 and version['minor'] >= 2)
                        or version['major'] == 4)):
            raise ApiError('Unsupported Immich version: requires 3.2.x–4.x structured search')
        key = self.request('GET', '/api-keys/me')
        if not isinstance(key, dict) or not isinstance(key.get('permissions'), list):
            raise ApiError('Cannot verify API key permissions')
        permissions = set(key['permissions'])
        required = READ_PERMISSIONS | (set() if dry_run else WRITE_PERMISSIONS)
        missing = required - permissions if 'all' not in permissions else set()
        if missing:
            raise ApiError('API key missing permissions: ' + ', '.join(sorted(missing)))
        user = self.request('GET', '/users/me')
        if not isinstance(user, dict) or not isinstance(user.get('id'), str) or not user['id']:
            raise ApiError('Cannot determine authenticated owner')
        self.owner = user['id']
        # Exercise the supported structured shape and cursor contract read-only.
        self.search({'visibility': {'eq': 'archive'}, 'trashedAt': {'eq': None}}, limit=1)
        return version

    def tags(self):
        tags = self.request('GET', '/tags')
        if not isinstance(tags, list):
            raise ApiError('Incomplete tag catalog')
        return tags

    def create_tag(self, name, parent=None):
        body = {'name': name}
        if parent:
            body['parentId'] = parent
        return self.request('POST', '/tags', body)

    def search(self, filters, *, limit=None):
        return list(self.iter_search(filters, limit=limit))

    def iter_search(self, filters, *, limit=None):
        """Finish retrieval before returning. Never mutate an offset-cursor page."""
        cursor, seen_cursors, ids, count = None, set(), set(), 0
        while limit is None or count < limit:
            size = 1000 if limit is None else min(1000, limit - count)
            body = {'filter': filters, 'size': size, 'withExif': False,
                    'withPeople': False, 'withStacked': True,
                    'orderBy': {'field': 'fileCreatedAt', 'direction': 'desc'}}
            if cursor:
                body['cursor'] = cursor
            result = self.request('POST', '/search/metadata', body)
            page = result.get('assets', {}) if isinstance(result, dict) else {}
            items = page.get('items')
            if not isinstance(items, list) or 'nextCursor' not in page:
                raise ApiError('Incomplete search response or unsupported cursor API')
            if len(items) > size:
                raise ApiError('Search returned more than the requested page size')
            for asset in items:
                if not isinstance(asset, dict) or not isinstance(asset.get('id'), str):
                    raise ApiError('Search asset is missing its ID')
                if asset['id'] in ids:
                    raise ApiError('Asset repeated across pages; library changed during retrieval; retry next cycle')
                ids.add(asset['id'])
                count += 1
                yield asset
            if count and count % 25000 == 0:
                logging.getLogger('immich-tagger').info('[immich-tagger] Search progress: %d assets retrieved', count)
            cursor = page['nextCursor']
            if cursor is None:
                break
            if not items or not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
                raise ApiError('Invalid or repeated pagination cursor')
            seen_cursors.add(cursor)

    def get_asset(self, asset_id):
        return self.request('GET', f'/assets/{asset_id}')

    def mutate(self, tag_id, ids, add):
        results = self.request('PUT' if add else 'DELETE', f'/tags/{tag_id}/assets', {'ids': ids})
        if not isinstance(results, list):
            raise ApiError('Missing tag operation results; outcome unknown')
        mapped = {r.get('id'): r for r in results if isinstance(r, dict)}
        succeeded = {i for i, r in mapped.items() if r.get('success') is True}
        # Idempotent retries may report duplicate/not_found after a lost response;
        # do not claim these as measured successful writes. Retry next cycle.
        return len(succeeded & set(ids)), set(ids) - succeeded
