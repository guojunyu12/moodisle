"""One-off price differences for an active prepaid web plan."""
import secrets
from plans import PRODUCTS, tier
from storage import ApiError, current_user, next_month, now, write


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS upgrade_quotes(
          id TEXT PRIMARY KEY,uid INTEGER NOT NULL REFERENCES users(id),term TEXT NOT NULL,
          previous TEXT NOT NULL,target TEXT NOT NULL,sku TEXT NOT NULL,cycle INTEGER NOT NULL,
          ends INTEGER NOT NULL,amount INTEGER NOT NULL,expires INTEGER NOT NULL,url TEXT);
        CREATE INDEX IF NOT EXISTS upgrade_quotes_for_member ON upgrade_quotes(uid,expires);
        CREATE TABLE IF NOT EXISTS upgrade_receipts(
          receipt TEXT PRIMARY KEY,quote TEXT NOT NULL,uid INTEGER NOT NULL,amount INTEGER NOT NULL,status TEXT NOT NULL);
    """)


def quote(db, member, offer):
    if not member or not offer or offer['interval'] == 'once' or not offer.get('tier'):
        return None
    previous, target = member['plan'], offer['tier']
    if previous == 'free' or tier(target)['credits'] <= tier(previous)['credits']:
        return None
    term = db.execute("""
        SELECT t.*,p.plan original_sku FROM prepaid_terms t JOIN purchases p ON p.external_id=t.receipt
        WHERE t.uid=? AND t.plan=? AND t.starts<=? AND t.ends>? ORDER BY t.starts DESC LIMIT 1
    """,(member['id'],previous,now(),now())).fetchone()
    if not term or (term['original_sku'] or '').startswith('sub_') or offer.get('subscription'):
        return None
    annual = (term['original_sku'] or '').endswith('_year')
    monthly_diff = round(PRODUCTS[target+'_month']['price']*100) - round(PRODUCTS[previous+'_month']['price']*100)
    # Include the current quota cycle in full. Each later cycle of an annual term has the annual unit price.
    renewal, remaining = member['reset'], 0
    while renewal < term['ends'] and remaining < 11:
        remaining += 1
        renewal = next_month(renewal)
    yearly_diff = round(PRODUCTS[target+'_year']['price']*100) - round(PRODUCTS[previous+'_year']['price']*100)
    return dict(term=term['receipt'],previous=previous,target=target,cycle=member['reset'],ends=term['ends'],
                amount=monthly_diff+(yearly_diff*remaining+6)//12 if annual else monthly_diff)


def checkout(db, uid, offer, origin, stripe):
    with write(db):
        q=quote(db,current_user(db,uid),offer)
        if not q:
            raise ApiError(409,'当前已无此升级报价，请刷新套餐页 / Refresh the plan quote.')
        prior=db.execute("""SELECT * FROM upgrade_quotes WHERE uid=? AND term=? AND cycle=? AND previous=? AND expires>?
                            ORDER BY expires DESC LIMIT 1""",(uid,q['term'],q['cycle'],q['previous'],now())).fetchone()
        if prior:
            if prior['target'] != q['target']:
                raise ApiError(409,'已有另一档升级结账在有效期内 / Another upgrade checkout is still open.')
            if prior['url']:
                return {'url':prior['url']}
            key,expires = prior['id'],prior['expires']
        else:
            key='up-'+secrets.token_hex(16)
            # Stripe requires at least 30 minutes for a Checkout Session. No cross-cycle upgrade quotes.
            expires=min(now()+3600,q['cycle'],q['ends'])
            if expires-now()<1900:
                raise ApiError(409,'当前周期即将结束，请在额度更新后升级 / Retry after your upcoming renewal.')
            db.execute('INSERT INTO upgrade_quotes VALUES(?,?,?,?,?,?,?,?,?,?,NULL)',
                       (key,uid,q['term'],q['previous'],q['target'],offer['id'],q['cycle'],q['ends'],q['amount'],expires))
        member=current_user(db,uid)
    params={'mode':'payment','expires_at':expires,'line_items[0][price_data][currency]':'cny',
            'line_items[0][price_data][product_data][name]':'Moodisle '+q['previous']+' → '+q['target'],
            'line_items[0][price_data][unit_amount]':q['amount'],'line_items[0][quantity]':1,
            'success_url':origin+'/zh/dashboard?tab=billing&checkout=complete','cancel_url':origin+'/zh/pricing',
            'client_reference_id':str(uid),'metadata[moodisle_uid]':str(uid),'metadata[moodisle_upgrade]':key}
    params['customer' if member['customer'] else 'customer_email']=member['customer'] or member['email']
    url=stripe('checkout/sessions',params,key)
    db.execute('UPDATE upgrade_quotes SET url=? WHERE id=?',(url,key))
    return {'url':url}


def fulfill(db, obj, meta, uid):
    q=db.execute('SELECT * FROM upgrade_quotes WHERE id=? AND uid=?',(meta['moodisle_upgrade'],uid)).fetchone()
    if not q or obj.get('mode')!='payment' or obj.get('payment_status')!='paid':
        return
    amount=obj.get('amount_total')
    if amount!=q['amount'] or obj.get('currency')!='cny':
        return
    receipt=obj['id']
    if not db.execute('INSERT OR IGNORE INTO upgrade_receipts VALUES(?,?,?,?,?)',
                      (receipt,q['id'],uid,amount,'review')).rowcount:
        return
    if not db.execute('INSERT OR IGNORE INTO purchases VALUES(?,?,?,?)',(receipt,uid,q['sku'],now())).rowcount:
        return
    db.execute('INSERT INTO payment_totals VALUES(?,?,?)',(receipt,amount,'CNY'))
    member=current_user(db,uid)
    same_term=member['paid_until']==q['ends'] and member['plan']==q['previous']
    if not same_term:
        # A delayed payment requiring reconciliation stays visible in billing history.
        return
    if not db.execute('UPDATE prepaid_terms SET plan=? WHERE receipt=? AND uid=? AND plan=?',
                      (q['target'],q['term'],uid,q['previous'])).rowcount:
        return
    delta=tier(q['target'])['credits']-tier(q['previous'])['credits']
    db.execute('UPDATE users SET plan=?,monthly=monthly+? WHERE id=?',(q['target'],delta,uid))
    db.execute("UPDATE upgrade_receipts SET status='applied' WHERE receipt=?",(receipt,))
