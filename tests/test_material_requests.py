"""Image requests count accounts and disclose voluntary notes only to verified reviewers."""
import unittest

import storage
from test_web import WebFlowFixture


class MaterialRequestTests(WebFlowFixture, unittest.TestCase):
    def test_review_and_voting(self):
        board = '/api/material-requests/ranking'
        submit = '/api/material-requests'
        topic = {'label': 'Ｎｅｅｄ  Cats', 'kind': 'missing', 'note': 'first'}
        self.assertEqual(self.req('GET', board)[0], 401)
        self.assertEqual(self.req('POST', submit, topic)[0], 401)
        reviewer, user = self.register('reviewer@example.test')
        author, _ = self.register('author@example.test')
        with storage.connect() as db:
            db.execute('INSERT INTO material_request_reviewers VALUES (?)', (user['email'].upper(),))
        self.assertEqual(self.req('GET', board, cookie=reviewer)[0], 403)
        self.assertFalse(self.req('GET', '/api/me', cookie=reviewer)[2]['capabilities']['review_requests'])
        with storage.connect() as db:
            db.execute('INSERT INTO verified_mail(uid,email) VALUES (?,?)', (user['id'],user['email']))
        self.assertTrue(self.req('GET', '/api/me', cookie=reviewer)[2]['capabilities']['review_requests'])
        for cookie, fields in [(author, topic), (author, dict(topic, label='need cats', note='revised', kind='irrelevant')),
                               (reviewer, dict(topic, note='cover')), (author, dict(topic, label='one vote'))]:
            self.assertEqual(self.req('POST', submit, fields, cookie)[0], 200)
        self.assertEqual(self.req('GET', board, cookie=author)[0], 403)
        code, _, data = self.req('GET', board+'?limit=1', cookie=reviewer)
        self.assertEqual(code, 200)
        self.assertTrue(data['has_more'])
        row, = data['items']
        self.assertEqual((row['people'],row['missing'],row['irrelevant']), (2,1,1))
        self.assertCountEqual(row['notes'], ['revised','cover'])
        self.assertNotIn('@example.test',str(row))
        page = self.req('GET', board+'?limit=1&offset=1', cookie=reviewer)[2]
        self.assertEqual(page['items'][0]['label'], 'one vote')
        self.assertFalse(page['has_more'])
        for changes in [{'label':' '},{'label':'a'*81},{'kind':'oops'},{'note':'a'*241}]:
            self.assertEqual(self.req('POST', submit, dict(topic, **changes), author)[0],400)
