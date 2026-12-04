"""Daily article matching through the authenticated web entry point."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import json
import threading
import unittest
from unittest.mock import patch

import server
import storage
from test_web import WebFlowFixture


class ArticleMatchQuotaTests(WebFlowFixture, unittest.TestCase):
    article = {'article': '收到，工作已经完成。\n终于等到下班啦！', 'count': 2}

    def setUp(self):
        self.cookie, self.user = self.register(self._testMethodName + '@example.test')
        fixtures = ExitStack()
        self.addCleanup(fixtures.close)
        items = [server.studio.public_item(i) for i in ('roger-pigeon', 'clockout-cat')]
        fixtures.enter_context(patch.object(server.studio, 'catalog', return_value=items))
        fixtures.enter_context(patch.object(server.studio, 'matching_model', return_value=(
            'https://text.example.test', 'test-model', 'fixture-key')))
        placements = [{'line': index, 'id': item['id']} for index, item in enumerate(items)]
        self.response = {'choices': [{'message': {'content': json.dumps({'placements': placements})}}]}
        self.model = fixtures.enter_context(patch.object(server.studio, 'request_model', return_value=self.response))

    def match(self, key, mode='ai'):
        status, _, data = self.req('POST', '/api/v1/match', dict(self.article, mode=mode),
                                   self.cookie, {'Idempotency-Key': key})
        return status, data

    def quota(self, cookie):
        return self.req('GET', '/api/me', cookie=cookie)[2]['article_match_quota']

    def test_three_free_articles_and_beijing_midnight(self):
        with storage.connect() as db:
            db.execute('UPDATE users SET monthly=0, pack=0 WHERE id=?', (self.user['id'],))
        other, _ = self.register('independent-match-quota@example.test')
        beijing = timezone(timedelta(hours=8))
        tomorrow = datetime.now(beijing).date() + timedelta(days=1)
        midnight = datetime.combine(tomorrow, datetime.min.time(), tzinfo=beijing)
        with patch.object(storage, 'now', return_value=int(midnight.timestamp()) - 1) as clock:
            quota = self.quota(self.cookie)
            self.assertEqual((quota['limit'], quota['remaining']), (3, 3))
            self.assertEqual(datetime.fromisoformat(quota['resets_at']), midnight)
            for used in range(1, 4):
                status, result = self.match(str(used))
                self.assertEqual(status, 200, result)
                self.assertEqual((len(result['placements']), result['credits']), (2, 0))
                self.assertEqual(result['article_match_quota']['remaining'], 3 - used)
            self.assertEqual(self.match('4')[0], 429)
            self.assertEqual(self.match('3'), (200, result))
            self.assertEqual(self.model.call_count, 3)
            self.assertEqual(self.quota(other)['remaining'], 3)
            clock.return_value = int(midnight.timestamp())
            self.assertEqual(self.quota(self.cookie)['remaining'], 3)
            status, result = self.match('4')
            self.assertEqual(status, 200, result)
            self.assertEqual(result['article_match_quota']['remaining'], 2)

    def test_failures_and_empty_results_release_the_slot(self):
        self.model.side_effect = storage.ApiError(502, 'Upstream unavailable')
        self.assertEqual(self.match('retry')[0], 502)
        self.assertEqual(self.quota(self.cookie)['remaining'], 3)
        self.model.side_effect = None
        self.model.return_value = {'choices': [{'message': {'content': '{"placements":[]}'}}]}
        status, result = self.match('empty')
        self.assertEqual(status, 200, result)
        self.assertEqual((result['placements'], self.quota(self.cookie)['remaining']), ([], 3))
        self.model.return_value = self.response
        status, result = self.match('retry')
        self.assertEqual(status, 200, result)
        self.assertEqual(self.quota(self.cookie)['remaining'], 2)

    def test_concurrent_requests_share_the_last_slot(self):
        self.assertEqual(self.match('first')[0], 200)
        self.assertEqual(self.match('second')[0], 200)
        started, release = threading.Event(), threading.Event()

        def await_model(*args, **kwargs):
            started.set()
            if not release.wait(5):
                raise storage.ApiError(502, 'Model timed out')
            return self.response

        self.model.side_effect = await_model
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.match, 'last')
            try:
                self.assertTrue(started.wait(3))
                self.assertEqual(self.match('last')[0], 409)
                self.assertEqual(self.match('overflow')[0], 429)
            finally:
                release.set()
            status, result = pending.result()
        self.assertEqual(status, 200, result)
        self.assertEqual(self.match('last'), (200, result))
        self.assertEqual((self.model.call_count, self.quota(self.cookie)['remaining']), (3, 0))

    def test_paid_ai_and_free_local_keep_placement_pricing(self):
        status, local = self.match('local', mode='local')
        self.assertEqual(status, 200, local)
        self.assertTrue(local['placements'])
        self.assertEqual(local['credits'], self.user['credits'] - 20 * len(local['placements']))
        self.assertEqual(self.quota(self.cookie)['remaining'], 3)
        self.model.assert_not_called()
        with storage.connect() as db:
            db.execute("UPDATE users SET plan='hobby', paid_until=? WHERE id=?",
                       (storage.now() + 86400, self.user['id']))
        self.assertIsNone(self.quota(self.cookie))
        for run in range(1, 5):
            status, paid = self.match(str(run))
            self.assertEqual(status, 200, paid)
            self.assertEqual(paid['credits'], local['credits'] - run * 40)
