"""Hosted Stripe Checkout. Fulfilment only follows a verified payment event."""
import hashlib
import hmac
import json
import os
import urllib.parse
import urllib.request
import upgrades
import subscriptions
from plans import PRODUCTS, SUBSCRIPTIONS, product
from storage import ApiError, current_user, next_month, now, write

PLANS=list(PRODUCTS.values())

def storefront(lang):
    if lang != 'en': return PLANS
    return [dict(PRODUCTS['free'],currency='USD'),*SUBSCRIPTIONS.values(),
            *(o for o in PLANS if o['interval']=='once')]

def price_id(plan):
    return os.getenv('STRIPE_'+plan.upper()+'_PRICE_ID','')

def available(plan):
    return bool(os.getenv('STRIPE_SECRET_KEY') and os.getenv('STRIPE_WEBHOOK_SECRET') and
                os.getenv('MOODISLE_PUBLIC_URL','').startswith('https://') and price_id(plan))

def stripe(path,params,key):
    request=urllib.request.Request('https://api.stripe.com/v1/'+path,
        data=urllib.parse.urlencode(params).encode(),headers={'Authorization':'Bearer '+os.environ['STRIPE_SECRET_KEY'],
        'Idempotency-Key':key, 'Stripe-Version':'2024-06-20'})
    try:
        with urllib.request.urlopen(request,timeout=25) as r:
            result=json.load(r)
            return result['url']
    except (OSError,ValueError,KeyError):
        raise ApiError(502,'支付服务暂时不可用 / Payment service unavailable.')

def checkout(db,row,plan,key,upgrade=False,lang=None):
    offer=product(plan)
    if not offer or plan=='free': raise ApiError(400,'未知套餐 / Unknown plan.')
    if not available(plan): raise ApiError(503,'此站点尚未配置在线收款 / Payments are not configured.')
    recurring=bool(offer.get('subscription'))
    language='en' if plan in SUBSCRIPTIONS or lang=='en' else 'zh'
    linked=subscriptions.active(db,row['id']) if row['plan']!='free' else None
    if linked and offer.get('tier'):
        return portal(row,key,language)
    if plan in SUBSCRIPTIONS and row['plan']!='free':
        raise ApiError(409,'请在当前预付期限结束后开通自动续订 / Switch to recurring billing after your prepaid term.')
    if upgrade:
        return upgrades.checkout(db,row['id'],offer,os.environ['MOODISLE_PUBLIC_URL'].rstrip('/'),stripe)
    if plan.startswith('pack_') and row['plan']=='free':
        raise ApiError(403,'额度包供付费套餐加购 / Credit packs require an active paid plan.')
    if plan=='hobby' and row['plan']=='hobby': raise ApiError(409,'当前已订阅此套餐 / Already subscribed.')
    # A user may double-click or return from an interrupted checkout. The same
    # unfinished cart reuses its Stripe idempotency key, including across restarts.
    with write(db):
        if plan in SUBSCRIPTIONS:
            other=db.execute("SELECT plan FROM checkout_intents WHERE uid=? AND substr(plan,1,4)='sub_' AND plan!=? AND expires>? LIMIT 1",
                             (row['id'],plan,now())).fetchone()
            if other:
                raise ApiError(409,'另一项订阅结账尚未结束 / Another subscription checkout is still active.')
        active=db.execute('SELECT * FROM checkout_intents WHERE uid=? AND plan=?',(row['id'],plan)).fetchone()
        if active and active['expires']>now():
            if active['url']: return {'url':active['url']}
            key=active['request_id']
        else:
            db.execute('INSERT OR REPLACE INTO checkout_intents VALUES(?,?,?,NULL,?)',
                       (row['id'],plan,key,now()+24*3600))
    base=os.environ['MOODISLE_PUBLIC_URL'].rstrip('/')
    metadata={'moodisle_uid':str(row['id']),'moodisle_plan':plan,'moodisle_request':key}
    params={'mode':'subscription' if recurring else 'payment','line_items[0][price]':price_id(plan),
            'line_items[0][quantity]':1,'success_url':base+'/'+language+'/dashboard?tab=billing&checkout=complete',
            'cancel_url':base+'/'+language+'/pricing','client_reference_id':str(row['id'])}
    if row['customer']: params['customer']=row['customer']
    else:
        params['customer_email']=row['email']
        if not recurring: params['customer_creation']='always'
    for k,v in metadata.items():
        params['metadata['+k+']']=v
        if recurring: params['subscription_data[metadata]['+k+']']=v
    url=stripe('checkout/sessions',params,'moodisle-checkout-'+str(row['id'])+'-'+key)
    db.execute('UPDATE checkout_intents SET url=? WHERE uid=? AND plan=? AND request_id=?',(url,row['id'],plan,key))
    return {'url':url}

def portal(row,key,lang=None):
    if not row['customer'] or not os.getenv('STRIPE_SECRET_KEY') or not os.getenv('MOODISLE_PUBLIC_URL'):
        raise ApiError(409,'暂无已连接的账单账户 / No billing account.')
    lang='en' if lang=='en' else 'zh'
    url=stripe('billing_portal/sessions',{'customer':row['customer'],'return_url':os.environ['MOODISLE_PUBLIC_URL'].rstrip('/')+'/'+lang+'/dashboard?tab=billing'},
               'moodisle-portal-'+str(row['id'])+'-'+key)
    return {'url':url}

def metadata_uid(meta):
    try:
        return int(meta.get('moodisle_uid',0))
    except (ValueError,TypeError):
        return 0

def webhook(db,raw,header):
    secret=os.getenv('STRIPE_WEBHOOK_SECRET','')
    if not secret: raise ApiError(503,'收款未配置 / Payments are not configured.')
    parts=[x.split('=',1) for x in header.split(',') if '=' in x]
    try:
        stamp=next(v for k,v in parts if k=='t')
        if abs(now()-int(stamp))>300: raise ValueError()
    except (ValueError,StopIteration):
        raise ApiError(400,'Invalid payment signature.')
    expected=hmac.new(secret.encode(),stamp.encode()+b'.'+raw,hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(v,expected) for k,v in parts if k=='v1'):
        raise ApiError(400,'Invalid payment signature.')
    try:
        event=json.loads(raw)
        kind=event['type']
        obj=event['data']['object']
        external=event['id']
    except (ValueError,KeyError,TypeError):
        raise ApiError(400,'Invalid event.')
    with write(db):
        if not db.execute('INSERT OR IGNORE INTO stripe_events VALUES(?,?)',(external,now())).rowcount: return
        if kind in ('checkout.session.completed','checkout.session.async_payment_succeeded'):
            meta=obj.get('metadata') or {}
            uid=metadata_uid(meta)
            if not uid or str(uid)!=obj.get('client_reference_id'): return
            if not db.execute('SELECT id FROM users WHERE id=?',(uid,)).fetchone(): return
            if meta.get('moodisle_upgrade'):
                return upgrades.fulfill(db,obj,meta,uid)
            if obj.get('payment_status')=='paid':
                db.execute('DELETE FROM checkout_intents WHERE uid=? AND plan=? AND request_id=?',
                           (uid,meta.get('moodisle_plan'),meta.get('moodisle_request')))
            if obj.get('customer'):
                db.execute('UPDATE users SET customer=COALESCE(customer,?) WHERE id=?',(obj['customer'],uid))
            sku=meta.get('moodisle_plan','')
            offer=product(sku)
            if not offer or sku in ('hobby','free') or obj.get('mode')!='payment' or obj.get('payment_status')!='paid':
                return
            if obj.get('amount_total')!=round(offer['price']*100) or obj.get('currency')!=offer['currency'].lower():
                return
            if not db.execute('INSERT OR IGNORE INTO purchases VALUES(?,?,?,?)',(obj['id'],uid,sku,now())).rowcount:
                return
            db.execute('INSERT INTO payment_totals VALUES(?,?,?)',(obj['id'],obj['amount_total'],obj['currency'].upper()))
            if offer['interval']=='once':
                db.execute('UPDATE users SET pack=pack+? WHERE id=?',(offer['credits'],uid))
            else:
                member=current_user(db,uid)
                last=db.execute('SELECT MAX(ends) FROM prepaid_terms WHERE uid=?',(uid,)).fetchone()[0] or 0
                starts=max(now(),member['paid_until'],last)
                ends=starts
                for _ in range(12 if offer['interval']=='year' else 1):
                    ends=next_month(ends)
                db.execute('INSERT INTO prepaid_terms VALUES(?,?,?,?,?)',(obj['id'],uid,offer['tier'],starts,ends))
                if starts<=now():
                    db.execute('UPDATE users SET plan=?,monthly=?,paid_until=?,reset=? WHERE id=?',
                               (offer['tier'],offer['credits'],ends,min(ends,next_month(starts)),uid))
        elif kind=='invoice.paid' and obj.get('status')=='paid':
            meta=(obj.get('subscription_details') or (obj.get('parent') or {}).get('subscription_details') or {}).get('metadata') or {}
            uid=metadata_uid(meta)
            if meta.get('moodisle_plan') in SUBSCRIPTIONS:
                return subscriptions.invoice(db,obj,meta,uid,price_id)
            if not uid or meta.get('moodisle_plan')!='hobby': return
            if not db.execute('SELECT id FROM users WHERE id=?',(uid,)).fetchone(): return
            periods=[]
            for line in obj.get('lines',{}).get('data',[]):
                price=(line.get('price') or {}).get('id') or ((line.get('pricing') or {}).get('price_details') or {}).get('price')
                if price and price==price_id('hobby'):
                    periods.append(int(line.get('period',{}).get('end',0)))
            expiry=max(periods,default=0)
            if expiry<=now(): return
            if db.execute('INSERT OR IGNORE INTO purchases VALUES(?,?,?,?)',(obj['id'],uid,'hobby',now())).rowcount:
                if isinstance(obj.get('amount_paid'),int) and obj.get('currency') in ('usd','cny'):
                    db.execute('INSERT INTO payment_totals VALUES(?,?,?)',(obj['id'],obj['amount_paid'],obj['currency'].upper()))
                db.execute("UPDATE users SET plan='hobby',monthly=10000,paid_until=?,reset=?,customer=COALESCE(customer,?) WHERE id=? AND paid_until<?",
                           (expiry,expiry,obj.get('customer'),uid,expiry))
