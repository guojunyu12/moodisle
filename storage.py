"""SQLite accounts, monthly allowances, immutable usage events and idempotent jobs."""
import calendar
import contextlib
import hashlib
import json
import os
import secrets
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / 'public'
DATA = Path(os.environ.get('MOODISLE_DATA_DIR', str(ROOT / 'data'))).resolve()
MEDIA = DATA / 'media'
FREE_ARTICLE_MATCHES = 3
JOB_TIMEOUT = 900

class ApiError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message
        super().__init__(message)

def now():
    return int(time.time())

def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec='seconds')

def next_month(ts):
    d = datetime.fromtimestamp(ts, timezone.utc)
    year, month = d.year + (d.month == 12), d.month % 12 + 1
    return int(d.replace(year=year, month=month, day=min(d.day, calendar.monthrange(year, month)[1])).timestamp())

def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

@contextlib.contextmanager
def connect():
    db = sqlite3.connect(DATA / 'moodisle.sqlite3', timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        yield db
    finally:
        db.close()

@contextlib.contextmanager
def write(db):
    db.execute('BEGIN IMMEDIATE')
    try:
        yield
        db.execute('COMMIT')
    except BaseException:
        db.execute('ROLLBACK')
        raise

def initialize():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    MEDIA.mkdir(mode=0o700, exist_ok=True)
    with connect() as db:
        from community import initialize as initialize_community
        db.execute('PRAGMA journal_mode=WAL')
        initialize_community(db)
        from sign_in import initialize as initialize_sign_in
        initialize_sign_in(db)
        from upgrades import initialize as initialize_upgrades
        initialize_upgrades(db)
        from subscriptions import initialize as initialize_subscriptions
        initialize_subscriptions(db)
        db.executescript("""
          CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
            salt BLOB NOT NULL, password BLOB NOT NULL, plan TEXT NOT NULL DEFAULT 'free',
            monthly INTEGER NOT NULL DEFAULT 1000 CHECK(monthly>=0), pack INTEGER NOT NULL DEFAULT 0 CHECK(pack>=0),
            reset INTEGER NOT NULL, paid_until INTEGER NOT NULL DEFAULT 0, customer TEXT UNIQUE);
          CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY, uid INTEGER REFERENCES users(id), expires INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS favorites(uid INTEGER REFERENCES users(id), item TEXT NOT NULL, created INTEGER NOT NULL,
            PRIMARY KEY(uid,item));
          CREATE TABLE IF NOT EXISTS material_folders(uid INTEGER NOT NULL REFERENCES users(id), id TEXT NOT NULL, name TEXT NOT NULL,
            PRIMARY KEY(uid,id), UNIQUE(uid,name COLLATE NOCASE));
          CREATE TABLE IF NOT EXISTS folder_items(uid INTEGER NOT NULL, folder_id TEXT NOT NULL, item TEXT NOT NULL,
            PRIMARY KEY(uid,folder_id,item), FOREIGN KEY(uid,folder_id) REFERENCES material_folders(uid,id) ON DELETE CASCADE,
            FOREIGN KEY(uid,item) REFERENCES favorites(uid,item) ON DELETE CASCADE);
          CREATE INDEX IF NOT EXISTS folder_items_by_favorite ON folder_items(uid,item);
          CREATE TABLE IF NOT EXISTS works(id TEXT PRIMARY KEY, uid INTEGER REFERENCES users(id), meta TEXT NOT NULL, created INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS reports(id TEXT PRIMARY KEY, item TEXT NOT NULL, reason TEXT NOT NULL,
            contact TEXT NOT NULL, visitor TEXT NOT NULL, day TEXT NOT NULL, created INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'open', UNIQUE(item,visitor,day));
          CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, uid INTEGER REFERENCES users(id), action TEXT NOT NULL,
            amount INTEGER NOT NULL, created INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS jobs(uid INTEGER REFERENCES users(id), request_id TEXT, fingerprint TEXT,
            monthly INTEGER, pack INTEGER, cycle INTEGER, created INTEGER NOT NULL, result TEXT, PRIMARY KEY(uid,request_id));
          CREATE TABLE IF NOT EXISTS active_generations(uid INTEGER NOT NULL, request_id TEXT NOT NULL,
            stage TEXT NOT NULL CHECK(stage IN ('preparing','rendering','saving')), PRIMARY KEY(uid,request_id),
            FOREIGN KEY(uid,request_id) REFERENCES jobs(uid,request_id) ON DELETE CASCADE);
          CREATE TABLE IF NOT EXISTS free_article_matches(uid INTEGER NOT NULL, request_id TEXT NOT NULL, resets_at TEXT NOT NULL,
            PRIMARY KEY(uid,request_id), FOREIGN KEY(uid,request_id) REFERENCES jobs(uid,request_id) ON DELETE CASCADE);
          CREATE INDEX IF NOT EXISTS article_matches_by_day ON free_article_matches(uid,resets_at);
          CREATE TABLE IF NOT EXISTS search_activity(id INTEGER PRIMARY KEY, query TEXT NOT NULL, item TEXT NOT NULL, visitor TEXT NOT NULL, day TEXT NOT NULL,
            UNIQUE(query,item,visitor,day));
          CREATE INDEX IF NOT EXISTS search_day ON search_activity(day);
          CREATE TABLE IF NOT EXISTS media_activity(item TEXT, action TEXT, visitor TEXT, day TEXT,
            PRIMARY KEY(item,action,visitor,day));
          CREATE INDEX IF NOT EXISTS media_day ON media_activity(day);
          CREATE TABLE IF NOT EXISTS rate(bucket TEXT, slot INTEGER, hits INTEGER NOT NULL, PRIMARY KEY(bucket,slot));
          CREATE TABLE IF NOT EXISTS stripe_events(id TEXT PRIMARY KEY, received INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS checkout_intents(uid INTEGER, plan TEXT, request_id TEXT, url TEXT,
            expires INTEGER, PRIMARY KEY(uid,plan));
          CREATE TABLE IF NOT EXISTS prepaid_terms(receipt TEXT PRIMARY KEY, uid INTEGER REFERENCES users(id),
            plan TEXT NOT NULL, starts INTEGER NOT NULL, ends INTEGER NOT NULL);
          CREATE INDEX IF NOT EXISTS prepaid_for_user ON prepaid_terms(uid,starts,ends);
          CREATE TABLE IF NOT EXISTS purchases(external_id TEXT PRIMARY KEY, uid INTEGER REFERENCES users(id), plan TEXT, created INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS payment_totals(receipt TEXT PRIMARY KEY REFERENCES purchases(external_id),minor INTEGER NOT NULL,currency TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS installation(name TEXT PRIMARY KEY,value TEXT);
        """)
        db.execute('INSERT OR IGNORE INTO installation VALUES(?,?)',('pepper',secrets.token_hex(32)))

def check_capacity(db, uid):
    from plans import tier
    member = current_user(db, uid)
    used = db.execute('SELECT COUNT(*) FROM works WHERE uid=?',(uid,)).fetchone()[0]
    if used >= tier(member['plan'])['capacity']:
        raise ApiError(409,'私人图库已满，请释放空间 / Private library is full.')

def current_user(db, uid):
    from plans import tier
    row = db.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
    at = now()
    if row and (row['reset'] <= at or (row['plan']!='free' and row['paid_until']<=at)):
        term=db.execute('SELECT * FROM prepaid_terms WHERE uid=? AND starts<=? AND ends>? ORDER BY starts DESC,rowid DESC LIMIT 1',
                        (uid,at,at)).fetchone()
        active=term['plan'] if term else 'free'
        reset=term['starts'] if term else row['reset']
        while reset<=at:
            reset=next_month(reset)
        expiry=term['ends'] if term else 0
        if expiry:
            reset=min(expiry,reset)
        db.execute("UPDATE users SET plan=?,monthly=?,reset=?,paid_until=? WHERE id=? AND reset=? AND plan=? AND paid_until=?",
                   (active,tier(active)['credits'],reset,expiry,uid,row['reset'],row['plan'],row['paid_until']))
        row=db.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
    return row

def profile(row):
    from plans import tier
    return dict(id=row['id'],email=row['email'],name=row['name'],plan=row['plan'],credits=row['monthly']+row['pack'],
                monthly_credits=row['monthly'],pack_credits=row['pack'],reset_at=iso(row['reset']),
                monthly_limit=tier(row['plan'])['credits'],capacity=tier(row['plan'])['capacity'],rpm=tier(row['plan'])['rpm'],
                paid_until=iso(row['paid_until']) if row['plan']!='free' and row['paid_until'] else None,
                billing_portal=bool(row['customer'] and os.getenv('STRIPE_SECRET_KEY')))

def password_hash(password,salt):
    return hashlib.pbkdf2_hmac('sha256',password.encode(),salt,600000)

def new_session(db,uid):
    token = secrets.token_urlsafe(32)
    db.execute('DELETE FROM sessions WHERE expires<?',(now(),))
    db.execute('INSERT INTO sessions VALUES(?,?,?)',(digest(token),uid,now()+30*86400))
    return token

def limit(db, bucket, max_hits, seconds=60):
    # Use the absolute expiration window for pruning counters of differing lengths.
    slot = (now()//seconds+1)*seconds
    with write(db):
        db.execute('DELETE FROM rate WHERE slot<=?',(now(),))
        db.execute('INSERT INTO rate VALUES(?,?,1) ON CONFLICT(bucket,slot) DO UPDATE SET hits=hits+1',(bucket,slot))
        hits = db.execute('SELECT hits FROM rate WHERE bucket=? AND slot=?',(bucket,slot)).fetchone()[0]
    if hits>max_hits:
        raise ApiError(429,'请求过于频繁，请稍后重试 / Too many requests.')

def subtract(db, uid, amount):
    row=current_user(db,uid)
    if row['monthly']+row['pack'] < amount:
        raise ApiError(402,'额度不足 / Insufficient credits.')
    monthly=min(row['monthly'],amount)
    pack=amount-monthly
    db.execute('UPDATE users SET monthly=monthly-?, pack=pack-? WHERE id=?',(monthly,pack,uid))
    return monthly,pack,row['reset']

def refund(db,row):
    db.execute('UPDATE users SET monthly=monthly+CASE WHEN reset=? THEN ? ELSE 0 END, pack=pack+? WHERE id=?',
               (row['cycle'],row['monthly'],row['pack'],row['uid']))

def article_match_quota(db, uid):
    at = now()
    offset = 8 * 3600  # Beijing midnight.
    resets_at = iso(((at + offset) // 86400 + 1) * 86400 - offset)
    used = db.execute("""
        SELECT COUNT(*) FROM free_article_matches AS m JOIN jobs AS j USING(uid,request_id)
        WHERE m.uid=? AND m.resets_at=? AND (j.result IS NOT NULL OR j.created>=?)
    """, (uid, resets_at, at - JOB_TIMEOUT)).fetchone()[0]
    return {'limit': FREE_ARTICLE_MATCHES, 'remaining': max(0, FREE_ARTICLE_MATCHES - used), 'resets_at': resets_at}

def generation_stage(db,uid,key):
    row=db.execute("""
        SELECT CASE WHEN json_extract(j.result,'$.item.mode') IN ('ai','local') THEN 'ready'
                    WHEN j.result IS NULL AND j.created>=? THEN g.stage END
        FROM jobs AS j LEFT JOIN active_generations AS g USING(uid,request_id)
        WHERE j.uid=? AND j.request_id=?
    """,(now()-JOB_TIMEOUT,uid,key)).fetchone()
    return row[0] if row else None

def set_generation_stage(db,uid,key,stage):
    db.execute('UPDATE active_generations SET stage=? WHERE uid=? AND request_id=?',(stage,uid,key))

def start_job(db,uid,key,fingerprint,cost,*,ai_article=False,generation=False):
    with write(db):
        member=current_user(db,uid)
        for row in db.execute('SELECT * FROM jobs WHERE uid=? AND result IS NULL AND created<?',(uid,now()-JOB_TIMEOUT)).fetchall():
            refund(db,row)
            db.execute('DELETE FROM jobs WHERE uid=? AND request_id=?',(uid,row['request_id']))
        row=db.execute('SELECT * FROM jobs WHERE uid=? AND request_id=?',(uid,key)).fetchone()
        if row:
            if row['fingerprint'] != fingerprint:
                raise ApiError(409,'本次请求编号已用于其他内容 / Idempotency key already used.')
            if row['result'] is None:
                raise ApiError(409,'请求处理中 / Request in progress.')
            return json.loads(row['result'])
        quota = article_match_quota(db, uid) if ai_article and member['plan'] == 'free' else None
        if quota and not quota['remaining']:
            raise ApiError(429, '今日 3 次免费文章 AI 配图已用完，北京时间 0 点恢复 / Daily limit reached. Try again after midnight Beijing time.')
        monthly,pack,cycle=subtract(db,uid,0 if quota else cost)
        db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,NULL)',(uid,key,fingerprint,monthly,pack,cycle,now()))
        if generation:
            db.execute("INSERT INTO active_generations(uid,request_id,stage) VALUES(?,?,'preparing')",(uid,key))
        if quota:
            db.execute('INSERT INTO free_article_matches(uid,request_id,resets_at) VALUES(?,?,?)',(uid,key,quota['resets_at']))
    return None

def cancel_job(db,uid,key):
    with write(db):
        row=db.execute('SELECT * FROM jobs WHERE uid=? AND request_id=? AND result IS NULL',(uid,key)).fetchone()
        if row:
            refund(db,row)
            db.execute('DELETE FROM jobs WHERE uid=? AND request_id=?',(uid,key))

def finish_job(db,uid,key,action,cost,result):
    row=db.execute('SELECT * FROM jobs WHERE uid=? AND request_id=? AND result IS NULL',(uid,key)).fetchone()
    if not row:
        raise ApiError(409,'任务已过期 / Job expired.')
    if action == 'match' and db.execute('SELECT 1 FROM free_article_matches WHERE uid=? AND request_id=?',(uid,key)).fetchone():
        cost = 0
        if not result['placements']:
            db.execute('DELETE FROM free_article_matches WHERE uid=? AND request_id=?',(uid,key))
        result['article_match_quota'] = article_match_quota(db, uid)
    reserved=row['monthly']+row['pack']
    if cost>reserved:
        raise ValueError('cost exceeds reservation')
    # A shorter match result may leave part of its reservation unused.
    unused=reserved-cost
    pack=min(row['pack'],unused)
    db.execute('UPDATE users SET pack=pack+?, monthly=monthly+CASE WHEN reset=? THEN ? ELSE 0 END WHERE id=?',
               (pack,row['cycle'],unused-pack,uid))
    db.execute('INSERT INTO ledger(uid,action,amount,created) VALUES(?,?,?,?)',(uid,action,cost,now()))
    result['credits']=profile(current_user(db,uid))['credits']
    db.execute('UPDATE jobs SET result=? WHERE uid=? AND request_id=?',(json.dumps(result,ensure_ascii=False),uid,key))
    if action in ('generate','compose'):
        db.execute('DELETE FROM active_generations WHERE uid=? AND request_id=?',(uid,key))
    return result
