from io import BytesIO
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from immich_tagger.api import ApiError, Client, NoRedirects


class Response(BytesIO):
    def __init__(self, value):
        super().__init__(json.dumps(value).encode())


class Opener:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def open(self, req, timeout):
        self.calls.append(req)
        result = next(self.responses)
        if isinstance(result, Exception):
            raise result
        return Response(result)


def page(ids, cursor=None):
    return {'assets': {'items': [{'id': i} for i in ids], 'nextCursor': cursor}}


class ApiTests(unittest.TestCase):
    def client(self, responses):
        self.delays = []
        client = Client('http://example.test', 'secret', sleep=self.delays.append)
        client.opener = Opener(responses)
        return client

    def test_paginated_cursor_and_minimal_metadata(self):
        client = self.client([page(['a', 'b'], 'cursor'), page(['c'])])
        self.assertEqual([a['id'] for a in client.search({'hasTags': {'eq': True}})], ['a', 'b', 'c'])
        requests = [json.loads(r.data) for r in client.opener.calls]
        self.assertEqual(requests[1]['cursor'], 'cursor')
        self.assertFalse(requests[0]['withExif'])
        self.assertTrue(requests[0]['withStacked'])
        self.assertEqual(requests[0]['orderBy'], {'field': 'fileCreatedAt', 'direction': 'desc'})

    def test_bounded_queue_no_topup_empty_or_small(self):
        for ids in ([], ['a'], [str(i) for i in range(1000)]):
            client = self.client([page(ids)])
            self.assertEqual(len(client.search({}, limit=1000)), len(ids))
            self.assertEqual(len(client.opener.calls), 1)
        client = self.client([page([str(i) for i in range(1000)], 'next')])
        self.assertEqual(len(client.search({}, limit=1000)), 1000)
        self.assertEqual(len(client.opener.calls), 1)

    def test_incomplete_repeated_or_invalid_pages(self):
        cases = [([{'assets': {'items': []}}]), [page(['a'], 'x'), page(['a'])],
                 [page([], 'next')], [page(['a'], 'x'), page(['b'], 'x')]]
        for responses in cases:
            with self.subTest(responses=responses), self.assertRaises(ApiError):
                self.client(responses).search({})

    def test_partial_retrieval_error(self):
        client = self.client([page(['a'], 'next'), HTTPError('url', 400, 'bad', {}, None)])
        with self.assertRaises(ApiError):
            client.search({})

    def test_auth_failure_no_retry_or_secret_log(self):
        client = self.client([HTTPError('url', 401, 'secret', {}, None)])
        with self.assertRaises(ApiError) as context:
            client.request('GET', '/tags')
        self.assertEqual(client.requests, 1)
        self.assertNotIn('secret', str(context.exception))

    def test_rate_limit_and_temporary_errors_retry(self):
        client = self.client([HTTPError('url', 429, 'limited', {'Retry-After': '7'}, None),
                              HTTPError('url', 503, 'busy', {}, None), []])
        self.assertEqual(client.tags(), [])
        self.assertEqual(client.requests, 3)
        self.assertIn(7, self.delays)
        self.assertIn(2, self.delays)

    def test_timeout_retries_bounded(self):
        client = self.client([URLError('secret')] * 4)
        with self.assertRaises(ApiError) as context:
            client.tags()
        self.assertEqual(client.requests, 4)
        self.assertNotIn('secret', str(context.exception))

    def test_partial_mutation_measured(self):
        client = self.client([[{'id': 'a', 'success': True}, {'id': 'b', 'success': False}]])
        self.assertEqual(client.mutate('queue', ['a', 'b', 'c'], True), (1, {'b', 'c'}))
        req = client.opener.calls[0]
        self.assertEqual(req.method, 'PUT')
        self.assertEqual(json.loads(req.data), {'ids': ['a', 'b', 'c']})
        client = self.client([[{'id': 'a', 'success': True}]])
        client.mutate('queue', ['a'], False)
        self.assertEqual(client.opener.calls[0].method, 'DELETE')
        self.assertTrue(client.opener.calls[0].full_url.endswith('/tags/queue/assets'))

    def test_version_and_minimum_permissions(self):
        versions = [{'major': 2, 'minor': 9}, {'major': 5, 'minor': 0}, {'major': 3, 'minor': 1}]
        for v in versions:
            with self.assertRaises(ApiError):
                self.client([v]).connect()
        client = self.client([{'major': 3, 'minor': 4, 'patch': 2}, {'permissions': ['asset.read']}])
        with self.assertRaisesRegex(ApiError, 'user.read'):
            client.connect()
        client = self.client([{'major': 3, 'minor': 4, 'patch': 2},
                              {'permissions': ['asset.read', 'tag.read', 'user.read']},
                              {'id': 'owner'}, page([])])
        client.connect(dry_run=True)
        self.assertEqual(client.owner, 'owner')
        client4 = self.client([{'major': 4, 'minor': 0, 'patch': 0},
                               {'permissions': ['asset.read', 'tag.read', 'user.read']},
                               {'id': 'owner'}, page([])])
        self.assertEqual(client4.connect(dry_run=True)['major'], 4)

        self.assertTrue(all(r.method == 'GET' or r.full_url.endswith('/search/metadata') for r in client.opener.calls))

    def test_redirects_and_empty_key(self):
        self.assertIsNone(NoRedirects().redirect_request(None, None, 302, '', {}, 'http://other'))
        with self.assertRaises(ApiError):
            Client('http://example.test', ' ')

    def test_dry_run_transport_rejects_mutations(self):
        client = self.client([])
        client.read_only = True
        for method, path in [('POST', '/tags'), ('PUT', '/tags/id/assets'), ('DELETE', '/tags/id/assets')]:
            with self.assertRaisesRegex(ApiError, 'Dry-run'):
                client.request(method, path, {})
        self.assertEqual(client.requests, 0)
