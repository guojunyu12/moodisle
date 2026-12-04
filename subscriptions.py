"""English storefront recurring subscriptions. Access follows settled invoice periods."""
from plans import SUBSCRIPTIONS, product, tier
from storage import current_user, next_month, now


def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS subscription_periods(
        receipt TEXT PRIMARY KEY REFERENCES purchases(external_id),uid INTEGER NOT NULL REFERENCES users(id),
        customer TEXT,subscription TEXT NOT NULL,sku TEXT NOT NULL,starts INTEGER NOT NULL,ends INTEGER NOT NULL)''')


def active(db, uid):
    return db.execute('SELECT * FROM subscription_periods WHERE uid=? AND starts<=? AND ends>? ORDER BY starts DESC, rowid DESC LIMIT 1',
                      (uid,now(),now())).fetchone()


def invoice(db, obj, meta, uid, price_id):
    if not uid or not db.execute('SELECT 1 FROM users WHERE id=?',(uid,)).fetchone():
        return
    ref=obj.get('subscription') or (obj.get('parent') or {}).get('subscription_details',{}).get('subscription')
    if not ref or not isinstance(ref,str):
        return
    # A portal plan change can retain original Checkout metadata. The paid line determines the new product.
    prices={price_id(k):k for k in SUBSCRIPTIONS if price_id(k)}
    eligible=[]
    for line in obj.get('lines',{}).get('data',[]):
        price=(line.get('price') or {}).get('id') or ((line.get('pricing') or {}).get('price_details') or {}).get('price')
        if price not in prices or line.get('amount',0)<0:
            continue
        period=line.get('period') or {}
        start,end=period.get('start'),period.get('end')
        if isinstance(start,int) and isinstance(end,int) and start<end:
            eligible.append((end,start,prices[price]))
    if not eligible or meta.get('moodisle_plan') not in SUBSCRIPTIONS:
        return
    end,start,sku=max(eligible)
    if obj.get('currency')!='usd':
        return
    receipt=obj['id']
    if not db.execute('INSERT OR IGNORE INTO purchases VALUES(?,?,?,?)',(receipt,uid,sku,now())).rowcount:
        return
    db.execute('INSERT INTO payment_totals VALUES(?,?,?)',(receipt,obj.get('amount_paid',0),'USD'))
    db.execute('INSERT INTO subscription_periods VALUES(?,?,?,?,?,?,?)',(receipt,uid,obj.get('customer'),ref,sku,start,end))
    offer=product(sku)
    # The common table describes paid coverage for both prepaid terms and subscriptions.
    db.execute('INSERT INTO prepaid_terms VALUES(?,?,?,?,?)',(receipt,uid,offer['tier'],start,end))
    if not start<=now()<end:
        return
    member=db.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
    current=active(db,uid)
    if not current or current['receipt']!=receipt or member['paid_until']>end:
        return
    if member['paid_until']==end and member['plan']!='free':
        balance=max(0,offer['credits']-(tier(member['plan'])['credits']-member['monthly']))
        reset=member['reset']
    else:
        balance=offer['credits']
        reset=next_month(start)
        while reset<=now(): reset=next_month(reset)
    db.execute('UPDATE users SET plan=?,monthly=?,reset=?,paid_until=?,customer=COALESCE(customer,?) WHERE id=?',
               (offer['tier'],balance,min(reset,end),end,obj.get('customer'),uid))
