"""Browser-session flows and payment fulfilment, using an isolated SQLite database."""
from contextlib import closing
from email.message import Message
import hashlib
import hmac
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request
from urllib.response import addinfourl

import base64
import io
import billing
import server
import sign_in
import storage


DASHSCOPE_ENDPOINT = 'https://ws-example.cn-beijing.maas.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation'
DASHSCOPE_CONFIG = {'MOODISLE_AI_BASE': DASHSCOPE_ENDPOINT, 'MOODISLE_IMAGE_MODEL': 'qwen-image-3.0',
                    'MOODISLE_AI_KEY': '', 'DASHSCOPE_API_KEY': 'test-workspace-key'}


def upstream_response(url, body, content_type):
    headers = Message()
    headers['Content-Type'] = content_type
    headers['Content-Length'] = str(len(body))
    return addinfourl(io.BytesIO(body), headers, url, 200)


def qwen_response(image):
    content = [{'image': image}]
    response = {'output': {'choices': [{'message': {'role': 'assistant', 'content': content}}]}}
    return upstream_response(DASHSCOPE_ENDPOINT, json.dumps(response).encode(), 'application/json')

class WebFlowFixture:
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        root=Path(cls.temp.name)
        cls.patches=[patch.object(storage,'DATA',root),patch.object(storage,'MEDIA',root/'media'),
                     patch.object(server,'MEDIA',root/'media'),patch.object(server.studio,'MEDIA',root/'media'),patch.dict('os.environ',{'MOODISLE_AI_KEY':'','DASHSCOPE_API_KEY':'',
                     'MOODISLE_TEXT_BASE':'','MOODISLE_TEXT_KEY':'','MOODISLE_TEXT_MODEL':'',
                     'MOODISLE_PUBLIC_URL':'','MOODISLE_SMTP_HOST':'','MOODISLE_SMTP_FROM':'',
                     'STRIPE_SECRET_KEY':'','STRIPE_WEBHOOK_SECRET':'test-secret',
                     'STRIPE_HOBBY_PRICE_ID':'price-test'})]
        for p in cls.patches: p.start()
        storage.initialize()
        cls.httpd=server.ThreadingHTTPServer(('127.0.0.1',0),server.Web)
        cls.thread=threading.Thread(target=cls.httpd.serve_forever,daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.thread.join()
        cls.httpd.server_close()
        for p in reversed(cls.patches): p.stop()
        cls.temp.cleanup()

    def req(self,method,path,body=None,cookie=None,headers=None):
        headers=dict(headers or {})
        if cookie: headers['Cookie']=cookie
        if isinstance(body,dict):
            body=json.dumps(body).encode()
            headers['Content-Type']='application/json'
        with closing(http.client.HTTPConnection('127.0.0.1',self.httpd.server_port,timeout=5)) as c:
            c.request(method,path,body=body,headers=headers)
            r=c.getresponse()
            data=r.read()
            if 'application/json' in r.getheader('Content-Type',''): data=json.loads(data)
            return r.status,dict(r.getheaders()),data

    def register(self,email):
        status,h,data=self.req('POST','/api/register',{'email':email,'password':'TestOnly1234'})
        self.assertEqual(status,200,data)
        return h['Set-Cookie'].split(';')[0],data['user']


class WebFlowTests(WebFlowFixture, unittest.TestCase):
    def test_prefixed_site_origin_cookie_and_markdown(self):
        origin='https://studio.example.test'
        base=origin+'/moodisle'
        headers={'Origin':origin,'Host':'studio.example.test'}
        with patch.dict('os.environ',{'MOODISLE_PUBLIC_URL':base+'/'}):
            status,result,_=self.req('POST','/api/register',{'email':'prefix@example.test','password':'TestOnly1234'},headers=headers)
            self.assertEqual(status,200)
            self.assertIn('Path=/moodisle/;',result['Set-Cookie'])
            self.assertIn('; Secure',result['Set-Cookie'])
            cookie=result['Set-Cookie'].split(';')[0]
            article={'article':'Coffee in the morning.','count':1,'mode':'local'}
            status,_,data=self.req('POST','/api/v1/match',article,cookie,headers)
            self.assertEqual(status,200)
            self.assertIn(base+'/assets/',data['markdown'])
            self.assertTrue(data['placements'][0]['image']['src'].startswith('/assets/'))
            for extra in ({'Origin':base},{'Origin':'https://other.example.test'},{'Sec-Fetch-Site':'cross-site'}):
                self.assertEqual(self.req('POST','/api/logout',{},cookie,headers|extra)[0],403)
            status,result,_=self.req('POST','/api/logout',{},cookie,headers)
            self.assertEqual(status,200)
            self.assertIn('Path=/moodisle/;',result['Set-Cookie'])

    def test_email_verified_signup_and_login(self):
        legacy,old=self.register('legacy-signin@example.test')
        address='email-code@example.test'
        password='EmailPassword123'
        fields={'email':address,'password':password,'confirm_password':password}
        config={'MOODISLE_SMTP_HOST':'mail.example.test','MOODISLE_SMTP_FROM':'sender@example.test'}
        with patch.dict('os.environ',config), patch.object(sign_in,'mail_code') as mail:
            self.assertTrue(self.req('GET','/api/auth/options')[2]['signup_code'])
            self.assertEqual(self.req('POST','/api/register',fields)[0],400)
            self.assertEqual(self.req('POST','/api/register',dict(fields,confirm_password='wrong'))[0],400)
            self.assertEqual(self.req('POST','/api/auth/email/signup/request',{'email':address})[2],{'received':True})
            email,signup,purpose=mail.call_args.args
            self.assertEqual((email,purpose),(address,'signup'))
            self.assertEqual(self.req('POST','/api/auth/email/login/confirm',{'email':address,'code':signup})[0],400)
            code,headers,created=self.req('POST','/api/register',dict(fields,code=signup))
            self.assertEqual((code,created['user']['name']),(200,'email-code'))
            self.assertIn('Set-Cookie',headers)
            self.assertEqual(self.req('POST','/api/register',dict(fields,code=signup))[0],400)
            self.assertEqual(self.req('POST','/api/auth/email/login/request',{'email':address})[0],200)
            _,login,purpose=mail.call_args.args
            self.assertEqual(purpose,'login')
            body={'email':address,'code':login}
            code,headers,_=self.req('POST','/api/auth/email/login/confirm',body)
            self.assertEqual(code,200)
            session=headers['Set-Cookie'].split(';')[0]
            self.assertEqual(self.req('GET','/api/me',cookie=session)[2]['user']['email'],address)
            self.assertEqual(self.req('POST','/api/auth/email/login/confirm',body)[0],400)
            old_email={'email':old['email']}
            sent=mail.call_count
            self.assertEqual(self.req('POST','/api/auth/email/login/request',old_email)[2],{'received':True})
            self.assertEqual(mail.call_count,sent)
            self.assertEqual(self.req('POST','/api/auth/recovery/request',old_email)[0],200)
            reset=mail.call_args.args[1]
            self.assertEqual(self.req('POST','/api/auth/email/login/confirm',dict(old_email,code=reset))[0],400)
            self.assertEqual(self.req('POST','/api/auth/recovery/confirm',dict(old_email,code=reset,password='ResetLegacy123'))[0],200)
            self.assertIsNone(self.req('GET','/api/me',cookie=legacy)[2]['user'])
            self.assertEqual(self.req('POST','/api/login',dict(old_email,password='TestOnly1234'))[0],401)
            self.assertEqual(self.req('POST','/api/auth/email/login/request',old_email)[0],200)
            self.assertEqual(self.req('POST','/api/auth/email/login/confirm',dict(old_email,code=mail.call_args.args[1]))[0],200)

    def test_studio(self):
        cookie,user=self.register('studio@example.test')
        other,_=self.register('other@example.test')
        self.assertEqual(user['credits'],1000)
        matches=self.req('GET','/api/v1/search?q=roger')[2]['items']
        self.assertTrue(matches)
        asset=matches[0]['id']
        self.assertEqual(self.req('POST','/api/favorites',{'id':asset},cookie)[0],200)
        self.assertEqual(self.req('GET','/api/favorites',cookie=cookie)[2]['items'][0]['id'],asset)
        self.assertEqual(self.req('DELETE','/api/favorites/'+asset,cookie=cookie)[2],{'saved':False})
        payload={'caption':'收到','description':'举手','mode':'local','reference_id':asset}
        idem={'Idempotency-Key':'test-generation'}
        status,_,data=self.req('POST','/api/v1/generate',payload,cookie,idem)
        self.assertEqual(status,200,data)
        self.assertEqual(data['credits'],1000)
        item=data['item']
        self.assertEqual(self.req('POST','/api/v1/generate',payload,cookie,idem)[2]['item']['id'],item['id'])
        self.assertEqual(len(self.req('GET','/api/library',cookie=cookie)[2]['items']),1)
        remix=dict(payload,reference_id=item['id'],caption='好')
        self.assertEqual(self.req('POST','/api/v1/generate',remix,cookie)[0],200)
        self.assertEqual(self.req('POST','/api/v1/generate',remix,other)[0],404)
        self.assertTrue(self.req('GET',item['src'],cookie=cookie)[2].startswith(b'\x89PNG'))
        self.assertEqual(self.req('GET',item['src'],cookie=other)[0],404)
        self.assertEqual(self.req('GET','/api/v1/memes/'+item['id'],cookie=other)[0],404)
        article={'article':'终于准时下班啦！\n\n谢谢同事，收到！','count':2,'commercial':False}
        status,_,m=self.req('POST','/api/v1/match',article,cookie,{'Idempotency-Key':'test-match'})
        self.assertEqual(status,200,m)
        self.assertEqual(self.req('GET','/api/web/generation-progress?request_id=test-match',cookie=cookie)[2],{'stage':None})
        self.assertGreater(len(m['placements']),0)
        self.assertIn('![',m['markdown'])
        self.assertEqual(m['credits'],1000-20*len(m['placements']))
        self.assertEqual(self.req('POST','/api/v1/match',article,cookie,{'Idempotency-Key':'test-match'})[2]['credits'],m['credits'])
        self.assertEqual(sum(x['amount'] for x in self.req('GET','/api/usage',cookie=cookie)[2]['daily']),1000-m['credits'])
        self.assertEqual(self.req('POST','/api/v1/generate',dict(payload,mode='ai'),cookie)[0],503)
        self.assertEqual(self.req('POST','/api/checkout',{'plan':'pack'},cookie)[0],503)
        self.assertEqual(self.req('POST','/api/logout',{},cookie,{'Origin':'https://other.example'})[0],403)
        self.assertEqual(self.req('GET','/api/me',cookie=cookie)[2]['user']['credits'],m['credits'])
        self.assertEqual(self.req('POST','/api/logout',{},cookie)[0],200)
        self.assertIsNone(self.req('GET','/api/me',cookie=cookie)[2]['user'])
        self.assertEqual(self.req('POST','/api/login',{'email':user['email'],'password':'TestOnly1234'})[0],200)

    def test_remix_and_markdown_keep_attribution(self):
        cookie,_=self.register('credit-export@example.test')
        source=next(x for x in server.studio.catalog() if x.get('attribution_required') and x.get('license','').startswith('CC-BY') and x.get('source_url') and x.get('license_url'))
        status,_,made=self.req('POST','/api/v1/generate',{'caption':'示例','description':'插图','mode':'local','reference_id':source['id']},cookie)
        self.assertEqual(status,200,made)
        item=made['item']
        raw=self.req('GET',item['src'],cookie=cookie)[2]
        embedded=server.studio.Image.open(io.BytesIO(raw)).info['Reference & attribution']
        markdown=server.studio.markdown('Example',[{'paragraph':0,'image':item}],'https://example.test')
        for url in (source['source_url'],source['license_url']):
            self.assertEqual(embedded.count(url),1)
            self.assertIn(url,markdown)
        self.assertIn('Captioned and composed',embedded)

    def test_reports_and_license_filter(self):
        report={'id':'clockout-cat','reason':'请核对素材来源','contact':'rights@example.test'}
        a=self.req('POST','/api/reports',report)
        b=self.req('POST','/api/reports',report)
        self.assertEqual((a[0],a[2]['received'],a[2]['duplicate']),(200,True,False))
        self.assertEqual((b[2]['reference'],b[2]['duplicate']),(a[2]['reference'],True))
        with storage.connect() as db:
            self.assertEqual(db.execute('SELECT reason FROM reports WHERE id=?',(a[2]['reference'],)).fetchone()[0],report['reason'])
        self.assertEqual(self.req('POST','/api/reports',dict(report,id='missing-id'))[0],404)
        self.assertEqual(self.req('GET','/api/keys')[0],404)
        self.assertEqual(self.req('POST','/mcp',{})[0],405)
        cookie,user=self.register('license@example.test')
        base=server.studio.public_item('clockout-cat')
        article={'article':'下班之后周五啦！','count':1,'commercial':True}
        private=dict(base,commercial=False,commercial_use=False,license='All rights reserved')
        with patch.object(server.studio,'catalog',return_value=[private]):
            self.assertEqual(self.req('GET','/api/v1/search?commercial=1')[2]['total'],0)
            result=self.req('POST','/api/v1/match',article,cookie)[2]
            self.assertEqual((result['credits'],result['placements'],result['markdown']),(1000,[],article['article']))
        authorized=dict(base,commercial=True,commercial_use=True,license='Fixture license')
        with patch.object(server.studio,'catalog',return_value=[authorized]):
            result=self.req('POST','/api/v1/match',article,cookie)[2]
            self.assertEqual((result['credits'],len(result['placements'])),(980,1))

    def test_model_protocol_and_refund(self):
        cookie,user=self.register('model@example.test')
        requests=[]
        image_bytes=io.BytesIO()
        server.studio.Image.new('RGB',(40,40),'purple').save(image_bytes,format='PNG')
        encoded=base64.b64encode(image_bytes.getvalue()).decode()
        class Model(server.BaseHTTPRequestHandler):
            def do_POST(self):
                data=self.rfile.read(int(self.headers['Content-Length']))
                requests.append((self.path,self.headers.get_content_type(),data))
                if self.path=='/v1/chat/completions':
                    response={'choices':[{'message':{'content':json.dumps({'placements':[{'line':0,'id':'roger-pigeon'}]})}}]}
                else:
                    response={'data':[{'b64_json':encoded}]}
                raw=json.dumps(response).encode()
                self.send_response(200)
                self.send_header('Content-Length',str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            def log_message(self,*args): pass
        mock=server.ThreadingHTTPServer(('127.0.0.1',0),Model)
        thread=threading.Thread(target=mock.serve_forever,daemon=True)
        thread.start()
        try:
            with patch.dict('os.environ',{'MOODISLE_AI_KEY':'test-only','MOODISLE_AI_BASE':f'http://127.0.0.1:{mock.server_port}/v1'}):
                payload={'caption':'收到','mode':'ai','reference_id':'roger-pigeon'}
                with patch.object(server.studio,'generate_ai',side_effect=storage.ApiError(502,'upstream error')):
                    self.assertEqual(self.req('POST','/api/v1/generate',payload,cookie,{'Idempotency-Key':'model-fail'})[0],502)
                self.assertEqual(self.req('GET','/api/web/generation-progress?request_id=model-fail',cookie=cookie)[2],{'stage':None})
                self.assertEqual(self.req('GET','/api/me',cookie=cookie)[2]['user']['credits'],1000)
                code,_,data=self.req('POST','/api/v1/generate',payload,cookie)
                self.assertEqual(code,200,data)
                self.assertEqual(data['credits'],500)
                self.assertEqual(requests[-1][:2],('/v1/images/edits','multipart/form-data'))
                with patch.dict('os.environ',{'MOODISLE_TEXT_MODEL':'test'}):
                    code,_,m=self.req('POST','/api/v1/match',{'article':'收到，已经处理好了。','count':2},cookie)
                self.assertEqual(code,200,m)
                self.assertEqual(m['credits'],500)
                self.assertEqual(m['placements'][0]['image']['id'],'roger-pigeon')
                self.assertEqual(requests[-1][0],'/v1/chat/completions')
        finally:
            mock.shutdown()
            thread.join()
            mock.server_close()

    def test_verified_fulfilment(self):
        cookie,user=self.register('billing@example.test')
        uid=user['id']
        def event(eid,kind,obj):
            body=json.dumps({'id':eid,'type':kind,'data':{'object':obj}}).encode()
            ts=str(storage.now())
            sig=hmac.new(b'test-secret',ts.encode()+b'.'+body,hashlib.sha256).hexdigest()
            return self.req('POST','/api/billing/webhook',body,headers={'Stripe-Signature':f't={ts},v1={sig}'})
        session={'id':'cs-test','metadata':{'moodisle_uid':str(uid),'moodisle_plan':'pack'},'client_reference_id':str(uid),
                 'customer':'cus-test','mode':'payment','payment_status':'paid','amount_total':990,'currency':'cny'}
        self.assertEqual(self.req('POST','/api/billing/webhook',b'bad')[0],400)
        self.assertEqual(event('ev1','checkout.session.completed',session)[0],200)
        self.assertEqual(event('ev2','checkout.session.async_payment_succeeded',session)[0],200)
        self.assertEqual(self.req('GET','/api/me',cookie=cookie)[2]['user']['credits'],2000)
        invoice={'id':'in-test','status':'paid','subscription_details':{'metadata':{'moodisle_uid':str(uid),'moodisle_plan':'hobby'}},
                 'customer':'cus-test','lines':{'data':[{'price':{'id':'price-test'},'period':{'end':storage.now()+86400}}]}}
        self.assertEqual(event('ev3','invoice.paid',invoice)[0],200)
        self.assertEqual(self.req('GET','/api/me',cookie=cookie)[2]['user']['credits'],11000)
        with storage.connect() as db:
            db.execute('UPDATE users SET reset=? WHERE id=?',(storage.now()-1,uid))
        profile=self.req('GET','/api/me',cookie=cookie)[2]['user']
        self.assertEqual((profile['plan'],profile['credits']),('free',2000))

    def test_public_gif_posters_are_static_and_respect_catalog_visibility(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server,'PUBLIC',Path(tmp)):
            assets=Path(tmp)/'assets'
            assets.mkdir()
            image=server.studio.Image.new('RGB',(768,128),'red')
            image.save(assets/'wave.gif',save_all=True,append_images=[server.studio.Image.new('RGB',image.size,'green')],duration=100)
            status,headers,body=self.req('GET','/gif-poster/assets/wave.gif')
            self.assertEqual((status,headers['Content-Type']),(200,'image/webp'))
            with server.studio.Image.open(io.BytesIO(body)) as still:
                self.assertEqual((still.n_frames,still.size),(1,(384,64)))
                self.assertGreater(still.convert('RGB').getpixel((0,0))[0],240)
            self.assertEqual(self.req('GET','/assets/wave.gif')[2],(assets/'wave.gif').read_bytes())
            demo=assets/'demo-reference'
            demo.mkdir()
            (demo/'wave.gif').write_bytes((assets/'wave.gif').read_bytes())
            with patch.dict('os.environ',MOODISLE_LOCAL_DEMO='0'):
                self.assertEqual(self.req('GET','/gif-poster/assets/demo-reference/wave.gif')[0],404)

    def test_private_upload_lifecycle(self):
        owner,user=self.register('image-owner@example.test')
        second,_=self.register('second-reader@example.test')
        upload=io.BytesIO()
        pic=server.studio.Image.new('RGB',(16,12),'green')
        pic.save(upload,'GIF',save_all=True,append_images=[server.studio.Image.new('RGB',(16,12),'blue')],duration=100,loop=0)
        payload={'image':'data:image/gif;base64,'+base64.b64encode(upload.getvalue()).decode(),
                 'title':'Private upload','tags':'exclusiveasset，personal','license':'owner','rights':True}
        self.assertEqual(self.req('POST','/api/library/upload',dict(payload,rights=False),owner)[0],400)
        key={'Idempotency-Key':'upload-a'}
        code,_,photo=self.req('POST','/api/library/upload',payload,owner,key)
        self.assertEqual(code,200,photo)
        self.assertEqual(self.req('GET','/api/web/generation-progress?request_id=upload-a',cookie=owner)[2],{'stage':None})
        item=photo['item']
        self.assertEqual(self.req('POST','/api/library/upload',payload,owner,key)[2]['item']['id'],item['id'])
        self.assertEqual((item['width'],item['height'],item['kind'],item['tags']),(16,12,'gif',['exclusiveasset','personal']))
        library=self.req('GET','/api/library',cookie=owner)[2]
        self.assertEqual((library['used'],library['capacity']),(1,500))
        search='/api/v1/search?q=exclusiveasset'
        self.assertEqual(self.req('GET',search,cookie=owner)[2]['items'][0]['id'],item['id'])
        self.assertEqual(self.req('GET',search,cookie=second)[2]['total'],0)
        for viewer in [None,second]:
            self.assertEqual(self.req('GET',item['src'],cookie=viewer)[0],404)
            self.assertEqual(self.req('GET',item['src']+'?poster=1',cookie=viewer)[0],404)
        status,headers,poster=self.req('GET',item['src']+'?poster=1',cookie=owner)
        self.assertEqual((status,headers['Content-Type'],headers['Cache-Control']),(200,'image/webp','no-store'))
        with server.studio.Image.open(io.BytesIO(poster)) as still:
            self.assertEqual(still.n_frames,1)
        blob=self.req('GET','/api/v1/memes/'+item['id']+'/download',cookie=owner)[2]
        self.assertEqual(server.studio.Image.open(io.BytesIO(blob)).n_frames,2)
        self.assertEqual(self.req('POST','/api/v1/generate',{'mode':'local','reference_id':item['id'],'description':'reaction'},owner)[0],200)
        with patch.dict(server.tier('free'),capacity=2):
            self.assertEqual(self.req('POST','/api/library/upload',payload,owner)[0],409)
        self.assertEqual(self.req('DELETE','/api/library/'+item['id'],cookie=second)[0],404)
        self.assertEqual(self.req('DELETE','/api/library/'+item['id'],cookie=owner)[0],200)
        self.assertEqual(self.req('GET',item['src'],cookie=owner)[0],404)
        self.assertEqual(self.req('GET','/api/library',cookie=owner)[2]['used'],1)
        usage=self.req('GET','/api/usage',cookie=owner)[2]
        self.assertIn({'action':'upload','calls':1,'amount':0},usage['sources'])

    def test_prepaid_and_credit_pack_receipts(self):
        cookie,user=self.register('prepaid@example.test')
        uid=user['id']
        def purchase(sku,cents,currency,receipt,event):
            obj={'id':receipt,'mode':'payment','payment_status':'paid','currency':currency,'amount_total':cents,
                 'client_reference_id':str(uid),'metadata':{'moodisle_uid':str(uid),'moodisle_plan':sku}}
            raw=json.dumps({'id':event,'type':'checkout.session.completed','data':{'object':obj}}).encode()
            stamp=str(storage.now())
            sig=hmac.new(b'test-secret',stamp.encode()+b'.'+raw,hashlib.sha256).hexdigest()
            return self.req('POST','/api/billing/webhook',raw,headers={'Stripe-Signature':f't={stamp},v1={sig}'})[0]
        with patch.object(billing,'available',return_value=True):
            self.assertEqual(self.req('POST','/api/checkout',{'plan':'pack_3k'},cookie)[0],403)
        self.assertEqual(purchase('pro_year',590,'cny','bad-price','wrong-total'),200)
        self.assertEqual(self.req('GET','/api/me',cookie=cookie)[2]['user']['plan'],'free')
        self.assertEqual(purchase('pro_year',59000,'cny','annual-pro','paid-annual'),200)
        self.assertEqual(purchase('pack_15k',2000,'usd','usd-pack','paid-pack'),200)
        self.assertEqual(purchase('pack_15k',2000,'usd','usd-pack','repeat-pack'),200)
        profile=self.req('GET','/api/me',cookie=cookie)[2]['user']
        self.assertEqual((profile['plan'],profile['monthly_limit'],profile['pack_credits'],profile['capacity']),('pro',50000,15000,10000))
        receipts=self.req('GET','/api/billing/history',cookie=cookie)[2]['items']
        self.assertEqual([(x['price'],x['currency']) for x in receipts],[(20,'USD'),(590,'CNY')])
        with storage.connect() as db:
            member=storage.current_user(db,uid)
            reset,expiry=member['reset'],member['paid_until']
            db.execute('UPDATE users SET monthly=3 WHERE id=?',(uid,))
            with patch.object(storage,'now',return_value=reset+1):
                renewed=storage.current_user(db,uid)
                self.assertEqual((renewed['plan'],renewed['monthly'],renewed['paid_until']),('pro',50000,expiry))
            with patch.object(storage,'now',return_value=expiry+1):
                expired=storage.current_user(db,uid)
                self.assertEqual((expired['plan'],expired['monthly'],expired['pack']),('free',1000,15000))


class GenerationProgressTests(WebFlowFixture, unittest.TestCase):
    def test_generation_progress_tracks_real_work(self):
        owner,_=self.register('progress@example.test')
        other,_=self.register('progress-other@example.test')
        progress='/api/web/generation-progress?request_id=progress-check'
        payload={'caption':'Ready','mode':'local','reference_id':'roger-pigeon'}
        key={'Idempotency-Key':'progress-check'}
        self.assertEqual(self.req('GET',progress)[0],401)
        self.assertEqual(self.req('GET',progress,cookie=owner)[2],{'stage':None})
        snapshots=[]

        def observe(operation):
            def wrapped(*args,**kwargs):
                snapshots.append(self.req('GET',progress,cookie=owner)[2])
                return operation(*args,**kwargs)
            return wrapped

        studio=server.studio
        with patch.object(studio,'reference',observe(studio.reference)), \
             patch.object(studio,'compose',observe(studio.compose)), \
             patch.object(studio.Image.Image,'save',observe(studio.Image.Image.save)):
            status,_,result=self.req('POST','/api/v1/generate',payload,owner,key)
        self.assertEqual(status,200,result)
        self.assertEqual(snapshots,[{'stage':'preparing'},{'stage':'rendering'},{'stage':'saving'}])
        status,headers,body=self.req('GET',progress,cookie=owner)
        self.assertEqual((status,headers['Cache-Control'],body),(200,'no-store',{'stage':'ready'}))
        self.assertEqual(self.req('GET',progress,cookie=other)[2],{'stage':None})


class QwenWebTests(WebFlowFixture, unittest.TestCase):
    def test_article_model_uses_workspace_text_route_and_charges_only_valid_placements(self):
        cookie, user = self.register('qwen-article@example.test')
        with storage.connect() as db:
            db.execute("UPDATE users SET plan='hobby', paid_until=? WHERE id=?",(storage.now()+86400,user['id']))
        base = DASHSCOPE_ENDPOINT.partition('/api/v1/')[0] + '/compatible-mode/v1'
        config = dict(DASHSCOPE_CONFIG, MOODISLE_TEXT_BASE=base, MOODISLE_TEXT_MODEL='qwen-flash')
        permitted = dict(server.studio.public_item('roger-pigeon'), commercial=True)
        excluded = dict(permitted, id='not-for-commercial-use', commercial=False)
        article = '# 工作笔记\n\n收到，已经处理好了。'
        choices = [{'line':0,'id':permitted['id']}, {'line':2,'id':excluded['id']},
                   {'line':'2','id':permitted['id'],'mood':'放心','reason':'确认事情已经办好。'}]
        response = {'choices':[{'message':{'content':json.dumps({'placements':choices})}}]}
        with patch.dict('os.environ',config), patch.object(server.studio,'catalog',return_value=[permitted,excluded]), \
                patch.object(server.studio,'request_model', return_value=response) as post:
            caps = self.req('GET','/api/me',cookie=cookie)[2]['capabilities']
            self.assertTrue(caps['ai'] and caps['ai_match'])
            body = {'article':article,'commercial':True,'count':2}
            req_id = {'Idempotency-Key':'semantic-sample'}
            status, _, result = self.req('POST','/api/v1/match',body,cookie,req_id)
            self.assertEqual(status,200,result)
            self.assertEqual(result['mode'],'ai')
            self.assertEqual(result['credits'],user['credits']-20)
            self.assertEqual([(p['paragraph'],p['image']['id'],p['mood']) for p in result['placements']],[(2,permitted['id'],'放心')])
            self.assertIn(permitted['src'],result['markdown'])
            self.assertEqual(self.req('POST','/api/v1/match',body,cookie,req_id)[2],result)
            post.assert_called_once()
            url, raw, _, key = post.call_args.args
            request = json.loads(raw)
            self.assertEqual((url,request['model'],key),(base+'/chat/completions','qwen-flash','test-workspace-key'))
            self.assertNotIn(excluded['id'],request['messages'][1]['content'])

    def test_separate_text_origin_needs_its_own_key(self):
        config = dict(DASHSCOPE_CONFIG, MOODISLE_TEXT_BASE='https://text.example.test/v1', MOODISLE_TEXT_MODEL='other')
        with patch.dict('os.environ',config):
            self.assertFalse(server.studio.matching_ai_available())
            with patch.dict('os.environ',MOODISLE_TEXT_KEY='text-only-test'):
                self.assertEqual(server.studio.matching_model(),('https://text.example.test/v1','other','text-only-test'))
                self.assertEqual(server.studio.image_api_key(),'test-workspace-key')

    def test_qwen_automatic_style_accepts_full_web_prompt_and_stores_image(self):
        cookie, user = self.register('qwen-prompt@example.test')
        scene = '竖幅户外人像摄影。深绿色藤蔓和橙色小花从报刊亭檐口自然垂落，微笑的成年女性手捧玫瑰，阳光在发梢形成金色轮廓光。'
        description = (scene * (4000 // len(scene) + 1))[:4000]
        payload = {'mode': 'ai', 'style': 'automatic', 'description': description}
        image = io.BytesIO()
        server.studio.Image.new('RGB', (40, 60), 'purple').save(image, 'PNG')
        image_uri = 'data:image/png;base64,' + base64.b64encode(image.getvalue()).decode()
        with patch.dict('os.environ', DASHSCOPE_CONFIG), patch('urllib.request.OpenerDirector.open', autospec=True) as transport:
            self.assertTrue(self.req('GET', '/api/me', cookie=cookie)[2]['capabilities']['ai'])
            self.assertEqual(self.req('POST', '/api/v1/generate', dict(payload, description=description + '。'), cookie)[0], 400)
            transport.assert_not_called()
            transport.return_value = qwen_response(image_uri)
            status, _, result = self.req('POST', '/api/v1/generate', payload, cookie)
            self.assertEqual(status, 200, result)
            transport.assert_called_once()
            request = transport.call_args.args[1]
            self.assertEqual((request.get_method(), request.full_url), ('POST', DASHSCOPE_ENDPOINT))
            self.assertEqual(request.get_header('Authorization'), 'Bearer test-workspace-key')
            self.assertEqual(request.get_header('Content-type').split(';')[0], 'application/json')
            body = json.loads(request.data)
            self.assertEqual(body['model'], 'qwen-image-3.0')
            self.assertEqual(body['parameters'], {'prompt_extend': True})
            self.assertEqual(body['input']['messages'], [{'role': 'user', 'content': [{'text': description}]}])
            self.assertEqual(result['credits'], user['credits'] - 500)
            item = result['item']
            self.assertEqual((item['width'], item['height'], item['mode']), (40, 60, 'ai'))
            status, _, stored_image = self.req('GET', item['src'], cookie=cookie)
            self.assertEqual(status, 200)
            with server.studio.Image.open(io.BytesIO(stored_image)) as saved:
                self.assertEqual(saved.convert('RGB').getpixel((0, 0)), (128, 0, 128))
            status, _, match = self.req('POST', '/api/v1/match', {'article': '下班啦，终于周五了！', 'count': 1}, cookie)
            self.assertEqual(status, 200, match)
            self.assertEqual(match['mode'], 'local')
            transport.assert_called_once()

    def test_qwen_reference_and_temporary_result_url_refund_then_retry(self):
        cookie, user = self.register('qwen-reference@example.test')
        reference = io.BytesIO()
        server.studio.Image.new('RGB', (512, 384), 'green').save(reference, 'PNG')
        payload = {'mode': 'ai', 'description': '给画面加上夕阳', 'style': 'automatic',
                   'image': 'data:image/png;base64,' + base64.b64encode(reference.getvalue()).decode()}
        result_url = 'https://dashscope-a717.oss-accelerate.aliyuncs.com/mock/render.png?signature=test'
        result_image = io.BytesIO()
        server.studio.Image.new('RGB', (40, 50), 'orange').save(result_image, 'PNG')
        idem = {'Idempotency-Key': 'qwen-reference'}
        with patch.dict('os.environ', DASHSCOPE_CONFIG), patch('urllib.request.OpenerDirector.open', autospec=True) as transport:
            transport.side_effect = [qwen_response(result_url), upstream_response(result_url, b'invalid raster', 'image/png'),
                                     qwen_response(result_url), upstream_response(result_url, result_image.getvalue(), 'image/png')]
            with self.assertLogs('studio', level='WARNING') as logs:
                status, _, error = self.req('POST', '/api/v1/generate', payload, cookie, idem)
            self.assertIn('host=dashscope-a717.oss-accelerate.aliyuncs.com', logs.output[0])
            self.assertNotIn('signature', logs.output[0])
            self.assertEqual(status, 502, error)
            self.assertEqual(self.req('GET', '/api/me', cookie=cookie)[2]['user']['credits'], user['credits'])
            self.assertEqual(self.req('GET', '/api/library', cookie=cookie)[2]['items'], [])
            status, _, result = self.req('POST', '/api/v1/generate', payload, cookie, idem)
            self.assertEqual(status, 200, result)
            self.assertEqual(result['credits'], user['credits'] - 500)
            self.assertEqual(self.req('POST', '/api/v1/generate', payload, cookie, idem)[2], result)
            self.assertEqual(transport.call_count, 4)
            generation, download = (call.args[1] for call in transport.call_args_list[-2:])
            self.assertEqual(generation.full_url, DASHSCOPE_ENDPOINT)
            content = json.loads(generation.data)['input']['messages'][0]['content']
            reference_data = next(part['image'] for part in content if 'image' in part)
            self.assertTrue(any('给画面加上夕阳' in part.get('text', '') for part in content))
            self.assertTrue(reference_data.startswith('data:image/'))
            with server.studio.Image.open(io.BytesIO(base64.b64decode(reference_data.partition(',')[2], validate=True))) as transmitted:
                self.assertEqual(transmitted.size, (512, 384))
            download = download if isinstance(download, Request) else Request(download)
            self.assertEqual((download.get_method(), download.full_url), ('GET', result_url))
            self.assertIsNone(download.get_header('Authorization'))
            self.assertTrue(result['item']['src'].startswith('/media/'))
            self.assertEqual((result['item']['width'], result['item']['height']), (40, 50))

    def test_qwen_result_bucket_scope(self):
        blob = io.BytesIO()
        server.studio.Image.new('RGB', (12, 15)).save(blob, 'PNG')
        for host in ('dashscope-result-bj.oss-cn-beijing.aliyuncs.com',
                     'dashscope-66f3.oss-cn-hangzhou.aliyuncs.com'):
            url = 'https://' + host + '/out.png?signature=private'
            with self.subTest(host=host), patch('urllib.request.OpenerDirector.open',
                    return_value=upstream_response(url, blob.getvalue(), 'image/png')):
                self.assertEqual(server.studio.dashscope_result(url).size, (12, 15))
        for origin in ('http://dashscope-a717.oss-accelerate.aliyuncs.com',
                       'https://dashscope-a717.oss-accelerate.aliyuncs.com.example.test',
                       'https://dashscope-a717.oss-accelerate.aliyuncs.com:9999',
                       'https://other-bucket.oss-cn-beijing.aliyuncs.com'):
            with self.subTest(origin=origin), patch('urllib.request.OpenerDirector.open') as transport:
                with self.assertRaises(ValueError):
                    server.studio.dashscope_result(origin + '/out.png')
                transport.assert_not_called()

    def test_qwen_http_error_logs_only_safe_diagnostics(self):
        info = {'request_id': '01234567-89ab-cdef-0123-456789abcdef', 'code': 'InvalidParameter',
                'message': 'private user prompt, signature=private, test-workspace-key'}
        failure = HTTPError(DASHSCOPE_ENDPOINT, 400, info['message'], Message(), io.BytesIO(json.dumps(info).encode()))
        with patch.dict('os.environ', DASHSCOPE_CONFIG), patch('urllib.request.urlopen', side_effect=failure):
            with self.assertLogs('studio', level='WARNING') as logs, self.assertRaises(storage.ApiError):
                server.studio.generate_ai(None, '', 'private user prompt', 'automatic')
        self.assertEqual(len(logs.output), 1)
        self.assertIn('error=HTTPError request_id=' + info['request_id'] + ' code=InvalidParameter', logs.output[0])
        for secret in ('private', 'signature', 'test-workspace-key', 'data:image'):
            self.assertNotIn(secret, logs.output[0])


if __name__=='__main__': unittest.main()
