from datetime import date, timedelta
from email.message import Message
from http.cookies import SimpleCookie
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import community
import server
import sign_in
import storage


class VisitorIPTests(unittest.TestCase):
    def test_accepts_one_address_only_from_the_enabled_loopback_proxy(self):
        cases = [
            ('1', '127.0.0.1', ['192.0.2.5'], '192.0.2.5'),
            ('1', '::1', ['2001:0DB8::00A'], '2001:db8::a'),
            ('1', '127.0.0.1', ['::ffff:192.0.2.5'], '192.0.2.5'),
            ('', '127.0.0.1', ['192.0.2.5'], '127.0.0.1'),
            ('0', '::1', ['192.0.2.5'], '::1'),
            ('1', '192.0.2.6', ['192.0.2.5'], '192.0.2.6'),
            ('1', 'localhost', ['192.0.2.5'], 'localhost'),
            ('1', '127.0.0.1', [], '127.0.0.1'),
            ('1', '127.0.0.1', ['192.0.2.5', '192.0.2.6'], '127.0.0.1'),
            ('1', '127.0.0.1', ['192.0.2.5, 192.0.2.6'], '127.0.0.1'),
            ('1', '127.0.0.1', ['fe80::1%eth0'], '127.0.0.1'),
            ('1', '127.0.0.1', ['invalid.host'], '127.0.0.1'),
        ]
        for enabled, peer, addresses, expected in cases:
            headers = Message()
            headers['X-Forwarded-For'] = '198.51.100.9'
            for address in addresses:
                headers['X-Real-IP'] = address
            with self.subTest(enabled=enabled, peer=peer, addresses=addresses), \
                    patch.dict('os.environ', {'MOODISLE_TRUST_LOCAL_PROXY': enabled, 'MOODISLE_TRUSTED_PROXY_IP':''}):
                self.assertEqual(server.visitor_ip(peer, headers), expected)

    def test_exact_proxy_ip_matches_only_the_configured_tcp_peer(self):
        headers = Message()
        headers['X-Real-IP'] = '192.0.2.5'
        for proxy, peer, expected in [
            ('172.18.0.8', '172.18.0.8', '192.0.2.5'),
            ('172.18.0.8', '172.18.0.9', '172.18.0.9'),
            ('172.18.0.8', '127.0.0.1', '127.0.0.1'),
            ('172.18.0.0/16', '172.18.0.8', '172.18.0.8'),
            ('proxy.local', '172.18.0.8', '172.18.0.8'),
            ('2001:db8::a', '2001:db8:0:0::a', '192.0.2.5'),
        ]:
            with self.subTest(proxy=proxy, peer=peer), patch.dict('os.environ', {
                    'MOODISLE_TRUST_LOCAL_PROXY':'0','MOODISLE_TRUSTED_PROXY_IP':proxy}):
                self.assertEqual(server.visitor_ip(peer, headers), expected)


class AccountAndActivityTests(unittest.TestCase):
    def setUp(self):
        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        folder = Path(area.name)
        for attr,value in (('DATA',folder),('MEDIA',folder/'media')):
            target = patch.object(storage,attr,value)
            target.start()
            self.addCleanup(target.stop)
        storage.initialize()
        self.conn = storage.connect()
        self.db = self.conn.__enter__()
        self.addCleanup(self.conn.__exit__,None,None,None)

    def test_email_recovery_rotates_sessions_and_consumes_the_code(self):
        self.db.execute("INSERT INTO users(email,name,password,salt,reset) VALUES('user@example.test','A',X'00',X'00',?)",(storage.next_month(storage.now()),))
        storage.new_session(self.db,1)
        data = {'email':'user@example.test'}
        with patch.dict('os.environ',{'MOODISLE_SMTP_HOST':'localhost','MOODISLE_SMTP_FROM':'site@example.test'}), patch.object(sign_in,'mail_code') as mail:
            self.assertTrue(sign_in.recovery(self.db,'request',data,'local')['received'])
            code = mail.call_args.args[1]
            self.assertEqual(len(code),6)
            self.assertNotEqual(self.db.execute('SELECT hash FROM recovery').fetchone()[0],code)
            wrong = dict(data,code=('0' if code[0]!='0' else '1')+code[1:],password='newpassword123')
            with self.assertRaises(storage.ApiError):
                sign_in.recovery(self.db,'confirm',wrong,'local')
            self.assertEqual(self.db.execute('SELECT tries FROM recovery').fetchone()[0],1)
            req = dict(wrong,code=code)
            self.assertTrue(sign_in.recovery(self.db,'confirm',req,'local')['changed'])
            with self.assertRaises(storage.ApiError):
                sign_in.recovery(self.db,'confirm',req,'local')
            self.assertFalse(self.db.execute('SELECT 1 FROM sessions').fetchone())
            row = self.db.execute('SELECT salt,password FROM users').fetchone()
            self.assertEqual(storage.password_hash(req['password'],row['salt']),row['password'])
            sign_in.recovery(self.db,'request',{'email':'absent@example.test'},'local')
            self.assertEqual(mail.call_count,1)

    def test_provider_state_pkce_and_sessions(self):
        for path in ('/../../elsewhere','/%2e%2e/%2e%2e/elsewhere'):
            self.assertEqual(sign_in.localized_next({'lang':'en','next':path}),'/en/dashboard')
        web = SimpleNamespace(db=self.db,query={'lang':'en','next':'/match'},origin='https://studio.example.test',
                              base_path='/moodisle',site_base='https://studio.example.test/moodisle',
                              client_ip='127.0.0.1',cookie=SimpleCookie(),send_bytes=Mock(),
                              cookie_header=lambda token,_:{'Set-Cookie':'session='+token})
        env = {'MOODISLE_GOOGLE_CLIENT_ID':'example','MOODISLE_GOOGLE_CLIENT_SECRET':'example'}
        def google(url,form=None,token=None):
            if form:
                self.assertTrue(form['code_verifier'])
                self.assertEqual(form['redirect_uri'],web.site_base+'/api/auth/google/callback')
                return {'access_token':'fake'}
            return {'sub':'42','name':'Example','email':'a@example.test','email_verified':True}
        with patch.dict('os.environ',env),patch.object(sign_in,'provider_json',google):
            sign_in.provider_login(web,'google','start')
            headers=web.send_bytes.call_args.args[3]
            params=parse_qs(urlsplit(headers['Location']).query)
            self.assertEqual(params['code_challenge_method'],['S256'])
            self.assertEqual(params['redirect_uri'],[web.site_base+'/api/auth/google/callback'])
            self.assertIn('Path=/moodisle/api/auth;',headers['Set-Cookie'])
            web.query={'state':params['state'][0],'code':'example'}
            with self.assertRaises(storage.ApiError):
                sign_in.provider_login(web,'google','callback')
            web.cookie.load(headers['Set-Cookie'].split(';')[0])
            sign_in.provider_login(web,'google','callback')
            headers=web.send_bytes.call_args.args[3]
            self.assertEqual(headers['Location'],'/moodisle/en/match')
            self.assertIn('Set-Cookie',headers)
            self.assertEqual(self.db.execute('SELECT COUNT(*) FROM users').fetchone()[0],1)
            with self.assertRaises(storage.ApiError):
                sign_in.provider_login(web,'google','callback')

    def test_email_code_resend_attempt_limits_and_expiry(self):
        env={'MOODISLE_SMTP_HOST':'fake.example.test','MOODISLE_SMTP_FROM':'site@example.test'}
        email='code-limit@example.test'
        def request():
            sign_in.request_email_challenge(self.db,'signup',{'email':email},'local')
        with patch.dict('os.environ',env),patch.object(sign_in,'mail_code') as mail,patch.object(sign_in.secrets,'randbelow',side_effect=[111111,222222,333333]):
            request()
            request()
            self.assertEqual(mail.call_args.args,(email,'222222','signup'))
            self.assertFalse(sign_in.consume_challenge(self.db,'signup',email,'111111'))
            for _ in range(4):
                self.assertFalse(sign_in.consume_challenge(self.db,'signup',email,'000000'))
            self.assertFalse(sign_in.consume_challenge(self.db,'signup',email,'222222'))
            request()
            with self.assertRaises(storage.ApiError) as blocked:
                request()
            self.assertEqual(blocked.exception.status,429)
            with patch.object(sign_in,'now',return_value=storage.now()+601):
                self.assertFalse(sign_in.consume_challenge(self.db,'signup',email,'333333'))
            self.assertEqual(mail.call_count,3)

    def test_ranking_and_support(self):
        today = date.fromisoformat(community.trending(self.db,[])['window_end'])
        for term,person,day in [('thanks','v',today),('thanks','v',today-timedelta(days=1)),('sleep','w',today)]:
            self.db.execute('INSERT INTO search_activity(query,item,visitor,day) VALUES(?,?,?,?)',(term,'',person,str(day)))
        self.db.execute('INSERT INTO media_activity VALUES(?,?,?,?)',('image','copy','v',str(today)))
        ranked=community.trending(self.db,[{'id':'image'}])
        topics={entry['tag']:entry for entry in ranked['tags']}
        self.assertEqual(topics['thanks']['count'],1)
        self.assertTrue(topics['sleep']['new_entry'])
        self.assertEqual(ranked['items'][0]['score'],3)
        feedback=community.add_feedback(self.db,None,'v',{'kind':'rights','subject':'License label','message':'Please review the listed author.'})
        self.assertEqual(self.db.execute('SELECT status FROM feedback WHERE reference=?',(feedback['reference'],)).fetchone()[0],'open')

    def test_paid_upgrade_preserves_end_date_and_consumed_credits(self):
        import upgrades
        from plans import product
        db=self.db
        start=storage.now()
        end=storage.next_month(start)
        uid=db.execute("INSERT INTO users(email,name,salt,password,plan,monthly,reset,paid_until) VALUES('m@example.test','M',X'00',X'00','hobby',9850,?,?)",(end,end)).lastrowid
        db.execute("INSERT INTO purchases VALUES('original',?,'hobby_month',?)",(uid,start))
        db.execute("INSERT INTO prepaid_terms VALUES('original',?,'hobby',?,?)",(uid,start,end))
        stripe=Mock(return_value='https://checkout.example.test/quote')
        offer=product('pro_month')
        self.assertEqual(upgrades.quote(db,storage.current_user(db,uid),offer)['amount'],3910)
        self.assertEqual(upgrades.checkout(db,uid,offer,'https://example.test',stripe),{'url':stripe.return_value})
        upgrades.checkout(db,uid,offer,'https://example.test',stripe)
        self.assertEqual(stripe.call_count,1)
        _,form,identifier=stripe.call_args.args
        self.assertEqual(form['line_items[0][price_data][unit_amount]'],3910)
        receipt=dict(id='rc',mode='payment',payment_status='paid',amount_total=3910,currency='cny')
        with storage.write(db):
            for _ in range(2):
                upgrades.fulfill(db,receipt,{'moodisle_upgrade':identifier},uid)
        row=storage.current_user(db,uid)
        self.assertEqual((row['plan'],row['monthly'],row['paid_until'],row['reset']),('pro',49850,end,end))
        self.assertEqual(db.execute('SELECT status FROM upgrade_receipts').fetchone()[0],'applied')

    def test_english_subscription_and_renewal(self):
        import billing
        import subscriptions
        db=self.db
        start=storage.now()
        end=start
        for _ in range(12):
            end=storage.next_month(end)
        uid=db.execute("INSERT INTO users(email,name,salt,password,reset) VALUES('s@example.test','S',X'00',X'00',?)",(end,)).lastrowid
        env={'MOODISLE_PUBLIC_URL':'https://example.test/moodisle','STRIPE_SUB_PRO_YEAR_PRICE_ID':'test-year','STRIPE_WEBHOOK_SECRET':'example','STRIPE_SECRET_KEY':'example'}
        offer=next(x for x in billing.storefront('en') if x['id']=='sub_pro_year')
        self.assertEqual((offer['price'],offer['currency'],offer['subscription']),(90,'USD',True))
        with patch.dict('os.environ',env),patch.object(billing,'stripe',return_value='https://checkout.example.test/recurring') as stub:
            billing.checkout(db,storage.current_user(db,uid),'sub_pro_year','request')
            self.assertEqual(stub.call_args.args[1]['mode'],'subscription')
            self.assertEqual(stub.call_args.args[1]['success_url'],'https://example.test/moodisle/en/dashboard?tab=billing&checkout=complete')
            self.assertEqual(stub.call_args.args[1]['cancel_url'],'https://example.test/moodisle/en/pricing')
            obj={'id':'inv','subscription':'sub-example','customer':'cus-example','amount_paid':9000,'currency':'usd','lines':{'data':[
                {'price':{'id':'test-year'},'amount':9000,'period':{'start':start,'end':end}}]}}
            meta={'moodisle_uid':str(uid),'moodisle_plan':'sub_pro_year'}
            with storage.write(db):
                subscriptions.invoice(db,obj,meta,uid,billing.price_id)
                subscriptions.invoice(db,obj,meta,uid,billing.price_id)
            member=storage.current_user(db,uid)
            self.assertEqual((member['plan'],member['monthly'],member['paid_until']),('pro',50000,end))
            self.assertEqual(member['reset'],storage.next_month(start))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM purchases').fetchone()[0],1)
            with patch.object(storage,'now',return_value=member['reset']+5):
                self.assertEqual(storage.current_user(db,uid)['plan'],'pro')
            with patch.object(storage,'now',return_value=end+1):
                self.assertEqual(storage.current_user(db,uid)['plan'],'free')
