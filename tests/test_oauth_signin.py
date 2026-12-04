import base64
import hashlib
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import sign_in
from test_web import WebFlowFixture


class OAuthSignInTests(WebFlowFixture, unittest.TestCase):
    base = 'https://studio.example.test/moodisle'

    def setUp(self):
        settings = patch.dict('os.environ', {
            'MOODISLE_PUBLIC_URL': self.base,
            'MOODISLE_GOOGLE_CLIENT_ID': 'test-google', 'MOODISLE_GOOGLE_CLIENT_SECRET': 'test-secret',
            'MOODISLE_GITHUB_CLIENT_ID': 'test-github', 'MOODISLE_GITHUB_CLIENT_SECRET': 'test-secret',
        })
        settings.start()
        self.addCleanup(settings.stop)

    def start(self, provider, destination):
        params = urlencode({'lang': 'en', 'next': destination})
        status, headers, _ = self.req('GET', f'/api/auth/{provider}/start?{params}')
        self.assertEqual(status, 303)
        query = parse_qs(urlsplit(headers['Location']).query)
        self.assertEqual(query['redirect_uri'], [self.base + f'/api/auth/{provider}/callback'])
        self.assertIn('; Secure', headers['Set-Cookie'])
        return query, headers['Set-Cookie'].split(';')[0]

    def callback(self, provider, state, cookie, **params):
        query = urlencode({'state': state[0], **params})
        status, headers, _ = self.req('GET', f'/api/auth/{provider}/callback?{query}', cookie=cookie)
        self.assertEqual(status, 303)
        return headers

    def test_private_github_email_and_cancellation_in_another_tab(self):
        google, google_cookie = self.start('google', '/match')
        github, github_cookie = self.start('github', '/generate?ref=test')
        self.assertNotEqual(github_cookie.split('=')[0], google_cookie.split('=')[0])
        self.assertEqual(set(github['scope'][0].split()), {'read:user', 'user:email'})
        cookies = google_cookie + '; ' + github_cookie
        cancelled = self.callback('google', google['state'], cookies, error='access_denied')
        location = urlsplit(cancelled['Location'])
        self.assertEqual(location.path, '/moodisle/en/login')
        self.assertEqual(parse_qs(location.query), {'auth_error': ['cancelled'], 'next': ['/match']})

        def provider(url, form=None, token=None):
            if url == sign_in.PROVIDERS['github'][1]:
                self.assertEqual(form['redirect_uri'], github['redirect_uri'][0])
                digest = hashlib.sha256(form['code_verifier'].encode()).digest()
                self.assertEqual(base64.urlsafe_b64encode(digest).decode().rstrip('='), github['code_challenge'][0])
                return {'access_token': 'test-grant'}
            self.assertEqual(token, 'test-grant')
            if url.endswith('/user/emails'):
                return [{'email': 'unverified@example.test', 'primary': True, 'verified': False},
                        {'email': 'private@example.test', 'primary': True, 'verified': True}]
            self.assertEqual(url, 'https://api.github.com/user')
            return {'id': 489, 'email': None, 'login': 'GitHub profile'}

        with patch.object(sign_in, 'provider_json', side_effect=provider):
            logged_in = self.callback('github', github['state'], cookies, code='example')
        self.assertEqual(logged_in['Location'], '/moodisle/en/generate?ref=test')
        session = logged_in['Set-Cookie'].split(';')[0]
        self.assertEqual(self.req('GET', '/api/me', cookie=session)[2]['user']['email'], 'private@example.test')
        replay = self.callback('github', github['state'], cookies, code='example')
        self.assertEqual(parse_qs(urlsplit(replay['Location']).query)['auth_error'], ['expired'])
        self.assertNotIn('Set-Cookie', replay)

    def test_missing_verified_email_and_existing_account_keep_original_destination(self):
        address = 'already-registered@example.test'
        self.register(address)
        for profile, reason in [({'email_verified': False}, 'email'), ({'email_verified': True}, 'existing')]:
            with self.subTest(reason=reason):
                state, cookie = self.start('google', '/library')
                responses = [{'access_token': 'test-token'}, dict(profile, email=address, sub='identity')]
                with patch.object(sign_in, 'provider_json', side_effect=responses):
                    result = self.callback('google', state['state'], cookie, code='example')
                self.assertNotIn('Set-Cookie', result)
                self.assertEqual(parse_qs(urlsplit(result['Location']).query),
                                 {'auth_error': [reason], 'next': ['/library']})

    def test_google_favorite_return_binds_this_intent_to_the_signed_in_user(self):
        token = '7ab9' * 8
        destination = '/search?q=cat&save_intent=' + token
        state, cookie = self.start('google', destination)
        responses = [{'access_token': 'test-token'}, {'email_verified': True, 'email': 'fav@example.test', 'sub': 'fav'}]
        with patch.object(sign_in, 'provider_json', side_effect=responses):
            result = self.callback('google', state['state'], cookie, code='example')
        session = result['Set-Cookie'].split(';')[0]
        uid = self.req('GET', '/api/me', cookie=session)[2]['user']['id']
        proof = hashlib.sha256(f'{token}:{uid}'.encode()).hexdigest()
        self.assertEqual(result['Location'], '/moodisle/en' + destination + '#save-account=' + proof)
