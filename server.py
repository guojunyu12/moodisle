#!/usr/bin/env python3
"""Moodisle's same-origin web application. Run python3 server.py --port 4173."""
import argparse
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

import billing
import article_history
import material_folders
from plans import tier, product
from storage import check_capacity
import community
import studio
import demo_queue
import source_guides
import source_categories
from storage import (ApiError, DATA, MEDIA, PUBLIC, article_match_quota, cancel_job, connect, current_user, digest,
                     finish_job, generation_stage, initialize, iso, limit, new_session, next_month, now,
                     password_hash, profile, set_generation_stage, start_job, write)

def text_arg(data,key,maximum,required=False):
    value=data.get(key,'')
    if value is None: value=''
    if not isinstance(value,str) or len(value)>maximum:
        raise ApiError(400,'字段无效 / Invalid field: '+key)
    value=value.strip()
    if required and not value:
        raise ApiError(400,'请填写 / Required: '+key)
    return value

def integer(value,low,high):
    if isinstance(value,bool): raise ApiError(400,'参数格式错误 / Invalid number.')
    try: n=int(str(value))
    except (TypeError,ValueError): raise ApiError(400,'参数格式错误 / Invalid number.')
    if n<low or n>high: raise ApiError(400,'参数超出范围 / Value out of range.')
    return n

def truth(value):
    return str(value).lower() in ('1','true','yes')

def visitor_ip(peer, headers):
    trust_loopback = os.getenv('MOODISLE_TRUST_LOCAL_PROXY') == '1'
    proxy = os.getenv('MOODISLE_TRUSTED_PROXY_IP','')
    if not trust_loopback and not proxy:
        return peer
    try:
        address = ipaddress.ip_address(peer)
        if not (trust_loopback and address.is_loopback) and not (
                proxy and '%' not in proxy and address == ipaddress.ip_address(proxy)):
            return peer
        values = headers.get_all('X-Real-IP', [])
        if len(values) != 1:
            return peer
        candidate = values[0].strip(' \t')
        if '%' in candidate:
            return peer
        address = ipaddress.ip_address(candidate)
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(address)
    except ValueError:
        return peer

def private_item(db,uid,item_id):
    if not uid: return None
    row=db.execute('SELECT meta FROM works WHERE uid=? AND id=?',(uid,item_id)).fetchone()
    return json.loads(row[0]) if row else None

def get_item(db,uid,item_id):
    item=studio.public_item(item_id) or private_item(db,uid,item_id)
    if not item: raise ApiError(404,'未找到图片 / Image not found.')
    return item

def counts(db):
    today=datetime.now(timezone.utc).date()
    lower=(today-timedelta(days=6)).isoformat()
    boost=(today-timedelta(days=1)).isoformat()
    tags=Counter()
    for r in db.execute("SELECT query, SUM(CASE WHEN day>=? THEN 2 ELSE 1 END) AS score, COUNT(*) AS hits FROM search_activity WHERE day>=? AND query!='' GROUP BY query ORDER BY score DESC,hits DESC,query",(boost,lower)):
        tags[r['query']]=r['hits']
    scores=Counter()
    for r in db.execute("SELECT item,SUM(CASE action WHEN 'download' THEN 3 WHEN 'favorite' THEN 2 ELSE 1 END) AS score FROM media_activity WHERE day>=? GROUP BY item",(lower,)):
        scores[r['item']]=r['score']
    recent=Counter()
    for r in db.execute("SELECT query, SUM(CASE WHEN day>=? THEN 1 ELSE 0 END) AS recent, SUM(CASE WHEN day<? THEN 1 ELSE 0 END) AS prior FROM search_activity WHERE day>=? AND query!='' GROUP BY query",(boost,boost,lower)):
        if r['recent'] and r['recent']*5>r['prior']*2:
            recent[r['query']]=r['recent']
    return tags,scores,recent

def in_window(date):
    return int(datetime.combine(date, datetime.min.time(), tzinfo=timezone.utc).timestamp())

class Web(BaseHTTPRequestHandler):
    server_version='Moodisle'
    def log_message(self, fmt, *args):
        # URLs (especially free-text searches and checkout redirects) stay outside logs.
        pass

    def send_bytes(self,body,ctype,status=200,headers=None):
        self.send_response(status)
        self.send_header('Content-Type',ctype)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','strict-origin-when-cross-origin')
        self.send_header('X-Frame-Options','SAMEORIGIN')
        self.send_header('Cache-Control','public, max-age=3600' if status==200 and self.route.startswith(('/assets/','/gif-poster/assets/')) else 'no-store')
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers()
        if self.command!='HEAD': self.wfile.write(body)

    def json_response(self,data,status=200,headers=None):
        self.send_bytes(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode(),'application/json; charset=utf-8',status,headers)

    def handle_one(self):
        self.route='/'
        try:
            url=urlsplit(self.path)
            self.client_ip=visitor_ip(self.client_address[0],self.headers)
            self.route=unquote(url.path).rstrip('/') or '/'
            self.query={k:v[-1] for k,v in parse_qs(url.query,max_num_fields=32).items()}
            host=self.headers.get('Host','')
            public=urlsplit(os.getenv('MOODISLE_PUBLIC_URL','').rstrip('/'))
            if not host or len(host)>254 or not re.fullmatch(r'[\w.\[\]:-]+',host):
                raise ApiError(400,'Invalid host.')
            hostpart=urlsplit('http://'+host).hostname
            allowed={'localhost','127.0.0.1','::1',self.server.server_address[0]}
            if public.hostname: allowed.add(public.hostname)
            if hostpart not in allowed: raise ApiError(403,'Unknown host.')
            self.origin=(public.scheme+'://'+public.netloc) if public.hostname else 'http://'+host
            self.base_path=public.path.rstrip('/')
            self.site_base=self.origin+self.base_path
            origin=self.headers.get('Origin')
            if origin and origin!=self.origin and (self.base_path or origin not in ('http://'+host,'https://'+host)):
                raise ApiError(403,'请求来源无效 / Invalid origin.')
            if self.headers.get('Sec-Fetch-Site')=='cross-site' and self.command not in ('GET','HEAD'):
                raise ApiError(403,'跨站请求无效 / Cross-site request rejected.')
            self.cookie=SimpleCookie()
            try: self.cookie.load(self.headers.get('Cookie',''))
            except CookieError: pass
            if self.route.startswith('/api/') or self.route.startswith('/media/'):
                with connect() as db:
                    self.db=db
                    self.uid=None
                    cookie=self.cookie.get('moodisle_session')
                    if cookie:
                        user=db.execute('SELECT uid FROM sessions WHERE hash=? AND expires>?',(digest(cookie.value),now())).fetchone()
                        if user:
                            self.uid=user[0]
                            current_user(db,self.uid)
                    result=self.api()
                    if result is not None: self.json_response(result)
            elif self.command in ('GET','HEAD'): self.static()
            else: raise ApiError(405,'Method not allowed.')
        except ApiError as err:
            self.json_response({'error':err.message},err.status)
        except (BrokenPipeError,ConnectionResetError):
            pass
        except (json.JSONDecodeError,UnicodeDecodeError,ValueError):
            self.json_response({'error':'请求格式无效 / Invalid request.'},400)
        except (OSError,sqlite3.Error):
            self.json_response({'error':'服务暂时不可用 / Service unavailable.'},503)
        except Exception:
            import traceback
            traceback.print_exc()
            self.json_response({'error':'请求未完成 / Request failed.'},500)

    do_GET=do_POST=do_DELETE=do_HEAD=handle_one

    def read_body(self,maximum=6*1024*1024):
        n=integer(self.headers.get('Content-Length',0),0,maximum)
        return self.rfile.read(n)

    def body(self):
        if self.headers.get_content_type()!='application/json':
            raise ApiError(415,'请发送 JSON / JSON content type required.')
        payload=json.loads(self.read_body() or b'{}')
        if not isinstance(payload,dict): raise ApiError(400,'Expected a JSON object.')
        return payload

    def cookie_header(self,token,expiry):
        secure='; Secure' if self.origin.startswith('https://') else ''
        return {'Set-Cookie':f'moodisle_session={token}; Path={self.base_path}/; HttpOnly; SameSite=Lax; Max-Age={expiry}'+secure}

    def require_user(self):
        if not self.uid: raise ApiError(401,'请先登录 / Sign in first.')
        return self.uid

    def favorite_owner(self):
        uid=self.require_user()
        if self.headers.get('X-Moodisle-Favorite-Owner',str(uid))!=str(uid):
            raise ApiError(409,'登录账号已切换，请刷新后再操作 / Your account has changed. Refresh this page.')
        return uid

    def file(self,path,download=''):
        if not path.is_file(): raise ApiError(404,'文件不存在 / File not found.')
        headers={}
        if download:
            headers['Content-Disposition']="attachment; filename*=UTF-8''"+quote(download)
        ctype=mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
        if ctype.startswith('text/') or ctype in ('application/json','application/javascript'):
            ctype+='; charset=utf-8'
        self.send_bytes(path.read_bytes(),ctype,headers=headers)

    def gif_poster(self,path):
        if not path.is_file() or path.suffix.lower() not in ('.gif','.webp','.png'):
            raise ApiError(404,'File not found.')
        self.send_bytes(studio.gif_poster(path,path.stat().st_mtime_ns),'image/webp')

    def demo_progress(self):
        import demo_resume
        library=studio.demo_path()
        if library is None: return {'available':False}
        folder=library.parent/'demo-sync'
        inventory=folder/'site-inventory.sqlite'
        ledger=folder/'media-cache.sqlite'
        if not inventory.is_file(): return {'available':False}
        categories={}
        try:
            with closing(sqlite3.connect(inventory.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
                indexed,located=db.execute("SELECT count(*),count(image_url) FROM items").fetchone()
                index_status=dict(db.execute("SELECT key,value FROM worker_state WHERE key IN "
                                             "('pause','stop_requested','seeded_at','running_since','worker_status','last_page_at','exit_reason','rate_probe_state','rate_retry_at')"))
                capture=demo_resume.category_checkpoint(folder,index_status)
                category_check=demo_resume.category_rate_check(folder,capture)
                if category_check and demo_resume.source_blocked(db,index_status):
                    category_check={}
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='category_page_captures'").fetchone():
                    for url, positions, terminal in db.execute('''SELECT collection_url,
                            sum(end_position-start_position+1), max(terminal)
                            FROM category_page_captures GROUP BY collection_url'''):
                        lang='zh' if urlsplit(url).path.startswith('/zh/') else 'en'
                        group=categories.setdefault(lang,{'positions':0,'last_pages':0})
                        group['positions']+=positions
                        group['last_pages']+=terminal
            status={}
            unavailable=0
            originals=0
            if ledger.is_file():
                with closing(sqlite3.connect(ledger.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
                    status=dict(db.execute("SELECT key,value FROM control WHERE key IN "
                                           "('status','pause','heartbeat','recovery_enabled','recovery_due','last_recovery_check')"))
                    unavailable=db.execute("SELECT count(*) FROM media WHERE state IN ('unsupported','gone')").fetchone()[0]
                    originals=db.execute("""SELECT count(DISTINCT asset_sha256) FROM media WHERE state='complete'
                                          AND asset_sha256=reference_sha256""").fetchone()[0]
        except sqlite3.Error:
            return {'available':False}
        try:
            state_file=folder/'category-capture-state.json'
            capturing=capture.get('state') in ('starting','running','backoff') and time.time()-state_file.stat().st_mtime<300
        except (OSError,ValueError):
            capturing=False
        media_status=status.get('status','')
        fetching=not status.get('pause') and media_status in ('downloading','running')
        indexing=capturing or (not index_status.get('pause') and index_status.get('worker_status')=='running')
        index_paused=not capturing and bool(index_status.get('pause') or index_status.get('worker_status')=='paused'
                                           or capture.get('state')=='paused')
        media_paused=bool(status.get('pause') or media_status in ('paused','stopped'))
        if fetching and index_paused: state='media_only'
        elif indexing and media_paused: state='index_only'
        elif fetching or indexing: state='running'
        elif media_paused or index_paused: state='paused'
        elif media_status=='current' and index_status.get('exit_reason')=='queue-exhausted': state='finished'
        else: state='idle'
        refusal=re.search(r'\bHTTP (401|403|429)\b',status.get('pause',''))
        return {'available':True,'indexed':indexed,'located':located,
                'verified':originals,'categories':categories,
                'unavailable':unavailable,'state':state,
                'category_http_status':(capture.get('service') or {}).get('http_status') if capture.get('state')=='paused' else None,
                'category_check_at':category_check.get('due') if category_check.get('state')=='waiting' else None,
                'category_check_state':category_check.get('state'),
                'media_http_status':int(refusal[1]) if refusal else None,
                'media_check_at':status.get('recovery_due') if status.get('recovery_enabled')=='1' and media_paused else None,
                'retry_at':index_status.get('rate_retry_at') if index_status.get('rate_probe_state')=='waiting' else None,
                'updated':max(status.get('heartbeat',''),status.get('last_recovery_check',''),
                              index_status.get('last_page_at',''),capture.get('at',''))}

    def static(self):
        import site_pages
        if self.route=='/demo-progress.json':
            return self.json_response(self.demo_progress())
        if self.route=='/demo-topics.json':
            index=PUBLIC/'assets'/'demo-reference'/'topics.json'
            if studio.demo_path() and index.is_file():
                return self.file(index)
            return self.json_response([])
        if self.route in ('/catalog.json','/browse-index.json','/home-index.json'):
            accepted=self.headers.get('Accept-Encoding','').lower()
            compressed=any(re.fullmatch(r'gzip(?:\s*;\s*q=(?!0(?:\.0*)?$)[\d.]+)?',token.strip()) for token in accepted.split(','))
            if self.route=='/home-index.json':
                import gzip
                body=json.dumps(studio.home_catalog(studio.catalog_version()),ensure_ascii=False,separators=(',',':')).encode()
                if compressed: body=gzip.compress(body,compresslevel=3,mtime=0)
            else:
                body=studio.browser_catalog(studio.catalog_version(),compressed,self.route=='/browse-index.json')
            headers={'Vary':'Accept-Encoding'}
            if compressed: headers['Content-Encoding']='gzip'
            return self.send_bytes(body,'application/json; charset=utf-8',headers=headers)
        poster=self.route.startswith('/gif-poster/assets/')
        source=self.route.removeprefix('/gif-poster') if poster else self.route
        if source.startswith(('/assets/demo-reference/','/assets/demo-topics/')) and not studio.demo_path():
            raise ApiError(404,'Not found.')
        if poster:
            file=PUBLIC.resolve()/source.lstrip('/')
            if any(part.startswith('.') for part in source.split('/')) or file.resolve()!=file:
                raise ApiError(404,'File not found.')
            return self.gif_poster(file)
        if self.route=='/robots.txt':
            return self.send_bytes(site_pages.robots(self.site_base),'text/plain; charset=utf-8')
        shard=re.fullmatch(r'/sitemap/(\d{1,5})\.xml',self.route)
        if self.route=='/sitemap.xml' or shard:
            payload=site_pages.sitemap(self.site_base,int(shard[1]) if shard else None)
            if payload is None: raise ApiError(404,'Not found.')
            return self.send_bytes(payload,'application/xml; charset=utf-8')
        # Catalog tags may contain punctuation such as "..." and never map to a file.
        if self.route=='/index.html':
            page,status=site_pages.document('/',self.site_base)
            return self.send_bytes(page,'text/html; charset=utf-8',status)
        if not re.fullmatch(r'/(?:zh/|en/)?tag/[^/]+',self.route):
            file=(PUBLIC/self.route.lstrip('/')).resolve()
            if not file.is_relative_to(PUBLIC.resolve()) or any(p.startswith('.') for p in self.route.split('/') if p):
                raise ApiError(404,'Not found.')
            if file.is_file(): return self.file(file)
            if Path(self.route).suffix or self.route.startswith(('/assets/','/api','/media','/mcp')):
                raise ApiError(404,'Not found.')
        page,status=site_pages.document(self.route,self.site_base)
        if status==404:
            requested=re.fullmatch(r'/(?:zh/|en/)?meme/([^/]+)',self.route)
            if requested:
                known=demo_queue.lookup('detail',requested[1])
                if known: page,status=site_pages.document(self.route,self.site_base,known_pending=known['state'])
        return self.send_bytes(page,'text/html; charset=utf-8',status)

    def idempotency_key(self):
        key=self.headers.get('Idempotency-Key') or secrets.token_hex(16)
        if not re.fullmatch('[A-Za-z0-9._:-]{1,128}',key): raise ApiError(400,'Invalid request ID.')
        return key

    def api(self):
        db=self.db
        path=self.route
        verb=self.command
        if path.startswith('/api/auth/'):
            from sign_in import dispatch
            return dispatch(self)
        if path == '/api/folders' or path.startswith('/api/folders/'):
            return material_folders.dispatch(self)
        if path == '/api/matches' and verb in ('GET','HEAD'):
            return article_history.recent(db, self.require_user(), integer(self.query.get('offset',0),0,1000000),
                                          integer(self.query.get('limit',20),1,100))
        saved_match = re.fullmatch(r'/api/matches/((?:[0-9a-f]{2}){1,128})(/edit)?', path)
        if saved_match:
            uid = self.require_user()
            try:
                key = bytes.fromhex(saved_match[1]).decode('ascii')
            except UnicodeDecodeError:
                raise article_history.not_found()
            if not saved_match[2] and verb in ('GET','HEAD'):
                return article_history.load(db, uid, key, self.site_base)
            if not saved_match[2] and verb == 'DELETE':
                return article_history.delete(db, uid, key)
            if saved_match[2] and verb == 'POST':
                return article_history.edit(db, uid, key, self.site_base, self.body())
        if verb in ('GET','HEAD'):
            if path=='/api/web/generation-progress':
                return {'stage':generation_stage(db,self.require_user(),self.query.get('request_id',''))}
            if path=='/api/material-requests/ranking':
                return community.ranked_requests(db,self.require_user(),integer(self.query.get('offset',0),0,1000000),
                                                 integer(self.query.get('limit',25),1,50))
            if path=='/api/me':
                user=profile(current_user(db,self.uid)) if self.uid else None
                quota=article_match_quota(db,self.uid) if user and user['plan']=='free' else None
                return {'user':user,'article_match_quota':quota,'capabilities':{'review_requests':community.can_review_requests(db,self.uid),
                        'ai':bool(studio.image_api_key()),'ai_match':studio.matching_ai_available(),
                        'payments':any(billing.available(x['id']) for x in [*billing.PLANS,*billing.SUBSCRIPTIONS.values()] if x['id']!='free')},'generation_cost':500}
            if path=='/api/plans':
                member=current_user(db,self.uid) if self.uid else None
                offers=[]
                recurring=billing.subscriptions.active(db,self.uid) if member else None
                for offer in billing.storefront(self.query.get('lang')):
                    item=dict(offer,available=offer['id']=='free' or billing.available(offer['id']))
                    upgrade=billing.upgrades.quote(db,member,offer)
                    if upgrade: item['upgrade_price']=upgrade['amount']/100
                    if recurring and offer.get('tier') and offer['id']!='free': item.update(manage=True,available=bool(member['customer'] and os.getenv('STRIPE_SECRET_KEY')))
                    offers.append(item)
                return {'items':offers,'currency':('USD' if self.query.get('lang')=='en' else 'CNY')}
            if path=='/api/v1/search': return self.search()
            if path=='/api/web/category-slots':
                return {'page':source_categories.collection(self.query.get('category'),self.query.get('lang'),
                    integer(self.query.get('offset',0),0,1000000),integer(self.query.get('limit',48),1,250),
                    include_progress='auto' if self.query.get('progress')=='auto' else self.query.get('progress')!='0',
                    source_page=self.query.get('source_page')=='1')}
            if path=='/api/web/guides':
                lang='zh' if self.query.get('lang')=='zh' else 'en'
                slug=self.query.get('slug')
                return {'guide':source_guides.detail(lang,slug,promote=self.command=='GET' and self.query.get('promote')!='0')} if slug else source_guides.index(lang)
            if path=='/api/v1/categories': return {'items':list(dict.fromkeys(x['category'] for x in studio.catalog()))}
            if path=='/api/v1/trending':
                return community.trending(db, studio.catalog())
            itempath=re.fullmatch(r'/api/v1/memes/([\w-]+)(/download)?',path)
            if itempath:
                if not itempath[2] and not itempath[1].startswith('work-') and not studio.public_item(itempath[1]):
                    waiting=demo_queue.lookup('detail',itempath[1],prioritize=self.command=='GET')
                    if waiting: return {'pending':waiting['state']=='queued','sync_state':waiting['state'],
                                        'title':waiting['title'],'reference_url':waiting['url']}
                item=get_item(db,self.uid,itempath[1])
                if self.command!='HEAD' and not item['src'].startswith('/media/'):
                    self.record_media(item['id'],'download' if itempath[2] else 'view')
                if itempath[2]:
                    file=MEDIA/Path(item['src']).name if item['src'].startswith('/media/') else PUBLIC/item['src'].lstrip('/')
                    return self.file(file,item['id']+file.suffix)
                return item
            media=re.fullmatch(r'/media/([\w-]+)\.(?:png|gif|webp)',path)
            if media:
                item=private_item(db,self.uid,media[1])
                if not item or item['src']!=path: raise ApiError(404,'File not found.')
                if self.query.get('poster')=='1':
                    return self.gif_poster(MEDIA/Path(path).name)
                return self.file(MEDIA/Path(path).name)
            if path=='/api/library':
                uid=self.require_user()
                works=[json.loads(r[0]) for r in db.execute('SELECT meta FROM works WHERE uid=? ORDER BY created DESC,rowid DESC',(uid,))]
                return {'items':works,'used':len(works),'capacity':tier(current_user(db,uid)['plan'])['capacity']}
            if path=='/api/billing/history':
                uid=self.require_user()
                result=[]
                for row in db.execute('SELECT p.*,t.minor,t.currency,(SELECT status FROM upgrade_receipts WHERE receipt=p.external_id) upgrade_status FROM purchases p LEFT JOIN payment_totals t ON p.external_id=t.receipt WHERE p.uid=? ORDER BY p.created DESC,p.rowid DESC LIMIT 100',(uid,)):
                    offer=product(row['plan'])
                    if offer:
                        result.append({'created':iso(row['created']),'sku':row['plan'],'tier':offer.get('tier'),
                                       'name':offer['name'],'interval':offer['interval'],'credits':offer['credits'],
                                       'upgrade_status':row['upgrade_status'],'price':row['minor']/100 if row['minor'] is not None else None,'currency':row['currency']})
                return {'items':result}
            if path=='/api/favorites':
                return {'items':[get_item(db,self.uid,r[0]) for r in db.execute('SELECT item FROM favorites WHERE uid=? ORDER BY created DESC,rowid DESC',(self.require_user(),)) if studio.public_item(r[0]) or private_item(db,self.uid,r[0])]}
            if path=='/api/usage':
                uid=self.require_user()
                today=datetime.now(timezone.utc).date()
                start=today-timedelta(days=29)
                events=[dict(action=r['action'],amount=r['amount'],created=iso(r['created'])) for r in db.execute('SELECT * FROM ledger WHERE uid=? ORDER BY id DESC LIMIT 100',(uid,))]
                amounts=Counter()
                for r in db.execute("SELECT date(created,'unixepoch') day,SUM(amount) total FROM ledger WHERE uid=? AND created>=? GROUP BY day",(uid,in_window(start))):
                    amounts[r['day']]=r['total']
                daily=[{'date':str(d),'amount':amounts[str(d)]} for d in (start+timedelta(days=i) for i in range(30))]
                groups=[dict(action=r['action'],calls=r['calls'],amount=r['amount']) for r in db.execute(
                    'SELECT action,COUNT(*) calls,SUM(amount) amount FROM ledger WHERE uid=? AND created>=? GROUP BY action',(uid,in_window(start)))]
                return {'items':events,'daily':daily,'sources':groups}
        if verb=='POST':
            if path=='/api/billing/webhook':
                billing.webhook(db,self.read_body(1024*1024),self.headers.get('Stripe-Signature',''))
                return {'received':True}
            payload=self.body()
            if path in ('/api/register','/api/login'): return self.authentication(path,payload)
            if path=='/api/logout':
                token=self.cookie.get('moodisle_session')
                if token: db.execute('DELETE FROM sessions WHERE hash=?',(digest(token.value),))
                self.json_response({'ok':True},headers=self.cookie_header('',0))
                return
            if path=='/api/library/upload': return self.upload(payload)
            if path in ('/api/v1/generate','/api/v1/match'): return self.work(path,payload)
            if path=='/api/support':
                return community.add_feedback(db,self.uid,self.visitor_day()[1],payload)
            if path=='/api/material-requests':
                return community.request_material(db,self.require_user(),payload)
            if path=='/api/sticker-copy':
                item_id=text_arg(payload,'id',120,True)
                if studio.public_item(item_id):
                    self.record_media(item_id,'copy')
                return {'ok':True}
            if path=='/api/reports':
                item=get_item(db,self.uid,text_arg(payload,'id',128,True))
                reason=text_arg(payload,'reason',1500,True)
                contact=text_arg(payload,'contact',254)
                day,visitor=self.visitor_day()
                limit(db,'report-'+visitor,12,3600)
                with write(db):
                    prior=db.execute('SELECT id FROM reports WHERE item=? AND visitor=? AND day=?',(item['id'],visitor,day)).fetchone()
                    if prior: return {'received':True,'duplicate':True,'reference':prior['id']}
                    reference='R-'+secrets.token_hex(6).upper()
                    db.execute('INSERT INTO reports(id,item,reason,contact,visitor,day,created) VALUES(?,?,?,?,?,?,?)',
                               (reference,item['id'],reason,contact,visitor,day,now()))
                return {'received':True,'duplicate':False,'reference':reference}
            if path=='/api/favorites':
                uid=self.favorite_owner()
                item=get_item(db,uid,text_arg(payload,'id',120,True))
                db.execute('INSERT OR IGNORE INTO favorites VALUES(?,?,?)',(uid,item['id'],now()))
                if not item['src'].startswith('/media/'):
                    self.record_media(item['id'],'favorite')
                return {'saved':True}
            if path in ('/api/checkout','/api/billing/portal'):
                user=current_user(db,self.require_user())
                limit(db,'checkout-'+str(self.uid),12)
                if path=='/api/checkout': return billing.checkout(db,user,text_arg(payload,'plan',32,True),self.idempotency_key(),payload.get('upgrade') is True,payload.get('lang'))
                return billing.portal(user,self.idempotency_key(),payload.get('lang'))
        if verb=='DELETE' and path.startswith('/api/library/'):
            uid=self.require_user()
            item_id=path.rsplit('/',1)[1]
            with write(db):
                item=private_item(db,uid,item_id)
                if not item: raise ApiError(404,'私人作品不存在 / Private artwork not found.')
                db.execute('DELETE FROM works WHERE uid=? AND id=?',(uid,item_id))
                db.execute('DELETE FROM favorites WHERE uid=? AND item=?',(uid,item_id))
            (MEDIA/Path(item['src']).name).unlink(missing_ok=True)
            return {'deleted':True}
        if verb=='DELETE' and path.startswith('/api/favorites/'):
            db.execute('DELETE FROM favorites WHERE uid=? AND item=?',(self.favorite_owner(),path.rsplit('/',1)[1]))
            return {'saved':False}
        raise ApiError(404,'没有这个地址 / Not found.')

    def authentication(self,path,data):
        from sign_in import consume_challenge, options, valid_email
        email=valid_email(text_arg(data,'email',254,True))
        pwd=data.get('password')
        if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email) or not isinstance(pwd,str) or len(pwd)>256:
            raise ApiError(400,'邮箱或密码格式无效 / Invalid email or password.')
        db=self.db
        peer=self.client_ip
        limit(db,'auth-'+peer,40,600)
        if path=='/api/register':
            if len(pwd)<8: raise ApiError(400,'密码至少 8 位 / Use at least eight characters.')
            verification=options()['signup_code']
            if ('confirm_password' in data or verification) and data.get('confirm_password')!=pwd:
                raise ApiError(400,'两次输入的密码不同 / The passwords do not match.')
            limit(db,'register-'+peer,15,3600)
            name=text_arg(data,'name',80) or email.split('@')[0]
            salt=secrets.token_bytes(24)
            hashed=password_hash(pwd,salt)
            try:
                with write(db):
                    valid=not verification or consume_challenge(db,'signup',email,data.get('code'))
                    if valid:
                        uid=db.execute('INSERT INTO users(email,name,salt,password,reset) VALUES(?,?,?,?,?)',(email,name,salt,hashed,next_month(now()))).lastrowid
                        if verification:
                            db.execute('INSERT INTO verified_mail VALUES(?,?)',(uid,email))
                        token=new_session(db,uid)
            except sqlite3.IntegrityError:
                raise ApiError(409,'邮箱已注册 / This email is registered.')
            if not valid: raise ApiError(400,'验证码无效或已过期 / Invalid or expired code.')
        else:
            row=db.execute('SELECT * FROM users WHERE email=?',(email,)).fetchone()
            hashed=password_hash(pwd,row['salt'] if row else b'Moodisle-sign-in')
            if not row or not hmac.compare_digest(hashed,row['password']): raise ApiError(401,'邮箱或密码错误 / Incorrect login.')
            uid=row['id']
            with write(db):
                if not db.execute('SELECT 1 FROM users WHERE id=? AND password=?',(uid,hashed)).fetchone():
                    raise ApiError(401,'邮箱或密码错误 / Incorrect login.')
                token=new_session(db,uid)
        self.json_response({'user':profile(current_user(db,uid))},headers=self.cookie_header(token,2592000))

    def visitor_day(self):
        pepper=self.db.execute("SELECT value FROM installation WHERE name='pepper'").fetchone()[0]
        subject='user:'+str(self.uid) if self.uid else 'guest:'+self.client_ip
        return datetime.now(timezone.utc).date().isoformat(),digest(pepper+'|'+subject)

    def record_media(self,item_id,action):
        day,visitor=self.visitor_day()
        self.db.execute('INSERT OR IGNORE INTO media_activity VALUES(?,?,?,?)',(item_id,action,visitor,day))

    def search(self):
        q=self.query
        query=text_arg(q,'q',120)
        category=text_arg(q,'category',120)
        tag=text_arg(q,'tag',120).lower()
        kind=text_arg(q,'kind',40)
        collection=text_arg(q,'collection',120)
        min_size=integer(q.get('min_size',0),0,50000)
        limit_n=integer(q.get('limit',50),1,250)
        offset=integer(q.get('offset',0),0,1000000)
        items=[]
        candidates=studio.catalog()
        clauses=studio.search_terms(query) if query else ()
        alternatives=studio.search_suggestion_terms(clauses) if not offset else []
        suggestion_pool=[]
        verified=truth(q.get('verified'))
        check_original=verified and collection and studio.demo_path()
        if self.uid and (query or tag):
            candidates=candidates+[json.loads(r[0]) for r in self.db.execute('SELECT meta FROM works WHERE uid=?',(self.uid,))]
        topic=demo_queue.lookup('tag',tag,lang=q.get('lang'),prioritize=self.command=='GET' and not offset) if tag else None
        members,terminal=demo_queue.category_members(collection,q.get('lang')) if collection else ({},False)
        by_id=studio.catalog_ids(studio.catalog_version()) if members or topic else {}
        topic_ranks=demo_queue.catalog_ranks(topic['members'],by_id) if topic else {}
        collection_ranks=demo_queue.catalog_ranks(members,by_id)
        for item in candidates:
            if collection and item['id'] not in collection_ranks:
                if (terminal and members) or collection not in studio.source_collections(item): continue
            if verified and item.get('reference_match') not in ('identical-bytes','identical-pixels'): continue
            if check_original:
                digest=item.get('asset_sha256')
                if (item.get('reference_match')!='identical-bytes' or not digest
                        or digest!=item.get('reference_sha256') or not source_categories.local_image(item.get('src'),digest)):
                    continue
            if category and category not in (item.get('category'),item.get('category_en')): continue
            if kind and kind not in ('all','any') and item.get('kind')!=kind: continue
            if topic and item['id'] not in topic_ranks: continue
            if tag and not topic and tag not in [v.lower() for v in item.get('tags',[])+item.get('tags_en',[])]: continue
            if truth(q.get('commercial')) and not item.get('commercial'): continue
            if truth(q.get('no_credit')) and item.get('attribution_required'): continue
            if min(item['width'],item['height'])<min_size: continue
            if alternatives: suggestion_pool.append(item)
            rank=studio.search_relevance(query,item,clauses)
            if query and rank<=0: continue
            items.append((rank,item))
        if q.get('sort') in ('popular','hot'):
            _,scores,_=counts(self.db)
            items.sort(key=lambda x:(scores[x[1]['id']],x[0]),reverse=True)
        elif q.get('sort') in ('new','latest'):
            items.reverse()
        elif (collection or topic) and not query:
            def position(hit):
                item=hit[1]
                if topic:
                    rank=topic_ranks.get(item['id'])
                    if rank is not None: return rank
                if item['id'] in collection_ranks: return collection_ranks[item['id']]
                index=(item.get('reference_positions') or {}).get(collection)
                if index is None and item.get('reference_collection')==collection: index=item.get('reference_position')
                return index if isinstance(index,int) else float('inf')
            items.sort(key=position)
        else: items.sort(key=lambda x:x[0],reverse=True)
        if (query or tag) and not truth(q.get('preview')) and not offset and self.command!='HEAD':
            limit(self.db,'search-'+self.client_ip,180)
            today,visitor=self.visitor_day()
            term=query or tag
            # Only aggregate known public vocabulary, keeping free-text searches private.
            vocab={t.lower() for x in studio.catalog() for t in x.get('tags',[])+x.get('tags_en',[])}
            if term.lower() in vocab:
                self.db.execute('INSERT OR IGNORE INTO search_activity(query,item,visitor,day) VALUES(?,?,?,?)',(term.lower(),'',visitor,today))
        answer={'items':[x[1] for x in items[offset:offset+limit_n]],'total':len(items)}
        if not items and suggestion_pool:
            suggestions=[]
            for term in alternatives:
                term_clauses=studio.search_terms(term)
                total=sum(1 for item in suggestion_pool if studio.search_relevance(term,item,term_clauses)>0)
                if total: suggestions.append({'query':term,'total':total})
            if suggestions: answer['suggestions']=suggestions
        if topic and topic['state']=='queued' and not items and not (query or kind or verified or q.get('commercial')):
            answer['pending_topic']=topic['url']
        return answer

    def upload(self,data):
        db=self.db
        uid=self.require_user()
        limit(db,'upload-'+str(uid),20)
        title=text_arg(data,'title',100,True)
        tags=[t.strip() for t in re.split('[,，]',text_arg(data,'tags',300)) if t.strip()][:20]
        license_code=text_arg(data,'license',40) or 'private'
        if data.get('rights') is not True or license_code not in ('private','owner','CC0-1.0','CC-BY-4.0','CC-BY-SA-4.0'):
            raise ApiError(400,'请确认图片许可与使用权 / Confirm image permissions.')
        raw,ext,width,height,kind=studio.uploaded_image(data.get('image'))
        fingerprint=digest('upload:'+json.dumps(data,ensure_ascii=False,sort_keys=True))
        key=self.idempotency_key()
        previous=start_job(db,uid,key,fingerprint,0)
        if previous is not None: return previous
        item_id='work-upload-'+secrets.token_hex(12)
        file=MEDIA/(item_id+'.'+ext)
        item=dict(id=item_id,src='/media/'+file.name,kind=kind,category='私人作品',category_en='Private work',
                  title=title,title_en=title,alt=title,alt_en=title,scene='',scene_en='',tags=tags,tags_en=tags,
                  mode='upload',width=width,height=height,license=license_code,commercial=False,created=iso(now()))
        try:
            with write(db):
                check_capacity(db,uid)
                file.write_bytes(raw)
                db.execute('INSERT INTO works VALUES(?,?,?,?)',(item_id,uid,json.dumps(item,ensure_ascii=False),now()))
                return finish_job(db,uid,key,'upload',0,{'item':item})
        except Exception:
            file.unlink(missing_ok=True)
            cancel_job(db,uid,key)
            raise

    def work(self,path,data):
        uid=self.require_user()
        db=self.db
        limit(db,'studio-'+str(uid),tier(current_user(db,uid)['plan'])['rpm'])
        key=self.idempotency_key()
        fingerprint=digest(path+json.dumps(data,sort_keys=True,separators=(',',':')))
        output=None
        reference_item=None
        if path.endswith('generate'):
            caption=text_arg(data,'caption',30)
            description=text_arg(data,'description',4000)
            if not caption and not description: raise ApiError(400,'请填写配文或画面描述 / Enter a caption or description.')
            mode=text_arg(data,'mode',20) or ('ai' if studio.image_api_key() else 'local')
            if mode not in ('local','ai'): raise ApiError(400,'无效模式 / Invalid mode.')
            if mode=='ai' and not studio.image_api_key(): raise ApiError(503,'尚未连接生图模型 / Image model not configured.')
            style=text_arg(data,'style',100) or ('automatic' if mode=='ai' else 'sticker')
            ref_id=text_arg(data,'reference_id',128)
            cost=500 if mode=='ai' else 0
            action='generate' if mode=='ai' else 'compose'
        else:
            article=text_arg(data,'article',24000,True)
            count=integer(data.get('count',4),1,8)
            mode='ai' if studio.matching_ai_available() and data.get('mode')!='local' else 'local'
            # Preserve the input Markdown byte-for-byte, aside from actual insertions.
            article=data['article']
            commercial=truth(data.get('commercial'))
            folder_id=text_arg(data,'folder_id',64)
            candidates=material_folders.images(db,uid,folder_id) if folder_id else studio.catalog()
            eligible=sum(1 for x in candidates if not commercial or x.get('commercial'))
            if folder_id and not eligible and not db.execute('SELECT 1 FROM jobs WHERE uid=? AND request_id=? AND result IS NOT NULL',(uid,key)).fetchone():
                material_folders.folder(db,uid,folder_id)
                raise ApiError(422,'素材夹内没有符合当前条件的图片，请添加收藏或更换素材范围 / No eligible images in this folder. Add favorites or change the source.')
            placements=studio.make_placements(article,count,commercial,False,candidates) if mode=='local' else None
            cost=20*(len(placements) if placements is not None else min(count,eligible,len(article.splitlines())))
            action='match'
        previous=start_job(db,uid,key,fingerprint,cost,ai_article=(action=='match' and mode=='ai'),generation=action!='match')
        if previous is not None:
            if action=='match' and ('revision' not in previous or folder_id):
                return article_history.load(db,uid,key,self.site_base)
            return previous
        try:
            if action=='match':
                if placements is None: placements=studio.make_placements(article,count,commercial,True,candidates)
                result={'placements':placements,'markdown':studio.markdown(article,placements,self.site_base),'mode':mode}
                if folder_id: result['folder_id']=folder_id
                created=db.execute('SELECT created FROM jobs WHERE uid=? AND request_id=?',(uid,key)).fetchone()[0]
                article_history.prepare(key,created,result,article,count,commercial,candidates)
                with write(db):
                    if folder_id:
                        material_folders.folder(db,uid,folder_id)
                        current=article_history.current_images(db,uid,result)
                        if any(p['image']['id'] not in current for p in placements):
                            raise ApiError(409,'素材夹在配图期间已更改，请重试 / The folder changed while matching. Please retry.')
                        article_history.update_controls(result,current)
                    return finish_job(db,uid,key,action,len(placements)*20,result)
            check_capacity(db,uid)
            owned=private_item(db,uid,ref_id) if ref_id.startswith('work-') else None
            ref=studio.reference(data,owned)
            if not data.get('image'):
                reference_item=owned or (studio.public_item(ref_id) if ref_id else None)
                if mode=='local' and not ref_id:
                    reference_item=max(studio.catalog(),key=lambda x:studio.relevance(description+' '+caption,x),default=None)
                    if reference_item:
                        ref=studio.reference({'reference_id':reference_item['id']})
            set_generation_stage(db,uid,key,'rendering')
            image=studio.generate_ai(ref,caption,description,style) if mode=='ai' else studio.compose(ref,caption,description,style)
            set_generation_stage(db,uid,key,'saving')
            item_id='work-'+secrets.token_hex(12)
            output=MEDIA/(item_id+'.png')
            from PIL.PngImagePlugin import PngInfo
            metadata=PngInfo()
            metadata.add_text('Creation mode','AI generated' if mode=='ai' else 'Template composition')
            title=caption or description[:80]
            tags=[style] if style!='automatic' else []
            item={'id':item_id,'src':'/media/'+item_id+'.png','kind':'meme','category':'私人作品','category_en':'Private work',
                  'title':title,'title_en':title,'alt':description or caption,'alt_en':description or caption,
                  'scene':description,'scene_en':description,'tags':tags,'tags_en':tags,'mode':mode,
                  'width':image.width,'height':image.height,'license':'private','commercial':False,'created':iso(now())}
            if reference_item and reference_item.get('attribution_required'):
                credit=reference_item.get('credit') or reference_item.get('author') or reference_item['title']
                for field in ('source_url','license_url'):
                    url=reference_item.get(field)
                    if url and url not in credit:
                        credit+=' · <'+url+'>'
                change='AI image variation made with Moodisle.' if mode=='ai' else 'Captioned and composed using Moodisle.'
                if change not in credit:
                    credit+=' '+change
                metadata.add_itxt('Reference & attribution',credit)
                metadata.add_text('Changes',change)
                item.update(credit=credit,attribution=reference_item.get('attribution') or reference_item.get('author'),attribution_required=True,author=reference_item.get('author'),
                            source_url=reference_item.get('source_url'),license_url=reference_item.get('license_url'),
                            license=reference_item['license'])
            image.save(output,format='PNG',pnginfo=metadata)
            with write(db):
                check_capacity(db,uid)
                db.execute('INSERT INTO works VALUES(?,?,?,?)',(item_id,uid,json.dumps(item,ensure_ascii=False),now()))
                return finish_job(db,uid,key,action,cost,{'item':item,'mode':mode})
        except Exception:
            if output and output.exists(): output.unlink()
            cancel_job(db,uid,key)
            raise

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',default=int(os.getenv('PORT','4173')),type=int)
    parser.add_argument('--host',default='127.0.0.1')
    args=parser.parse_args()
    try:
        loopback=ipaddress.ip_address(args.host).is_loopback
    except ValueError:
        loopback=args.host=='localhost'
    if not loopback:
        os.environ['MOODISLE_LOCAL_DEMO']='0'
    initialize()
    with ThreadingHTTPServer((args.host,args.port),Web) as server:
        print(f'Moodisle is listening on http://{args.host}:{server.server_port}',flush=True)
        import demo_resume
        demo_resume.on_open(args.host, args.port, DATA, studio.demo_path())
        server.serve_forever()

if __name__=='__main__': main()
