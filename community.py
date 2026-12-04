"""Site activity, ranking and feedback for the browser experience."""
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone

from storage import iso, now, limit, write, ApiError


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS feedback(
        reference TEXT PRIMARY KEY, kind TEXT NOT NULL, subject TEXT NOT NULL,
        message TEXT NOT NULL, contact TEXT, uid INTEGER REFERENCES users(id),
        created INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'open')""")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS material_request_votes(
            term TEXT NOT NULL, uid INTEGER NOT NULL REFERENCES users(id), label TEXT NOT NULL,
            kind TEXT NOT NULL, note TEXT NOT NULL, updated INTEGER NOT NULL,
            PRIMARY KEY(term,uid));
        CREATE TABLE IF NOT EXISTS material_request_reviewers(email TEXT COLLATE NOCASE PRIMARY KEY);
    """)


def can_review_requests(db, uid):
    return bool(uid and db.execute("""
        SELECT 1 FROM material_request_reviewers r JOIN verified_mail v ON r.email=v.email
        JOIN users u ON u.id=v.uid AND lower(u.email)=lower(v.email) WHERE u.id=?
    """, (uid,)).fetchone())


def request_material(db, uid, data):
    label, note, kind = (data.get(k, '') for k in ('label','note','kind'))
    if not all(isinstance(s,str) for s in (label,note,kind)) or kind not in ('missing','irrelevant'):
        raise ApiError(400, '请检查点单内容 / Check your request.')
    label = ' '.join(unicodedata.normalize('NFKC',label).split())
    note = note.strip()
    if not 1 <= len(label) <= 80 or len(note) > 240:
        raise ApiError(400, '求图词限 80 字，用途限 240 字 / Use up to 80 characters for the topic and 240 for the note.')
    limit(db, 'material-request-' + str(uid), 20, 3600)
    with write(db):
        db.execute("""
            INSERT INTO material_request_votes(term,uid,label,kind,note,updated) VALUES(?,?,?,?,?,?)
            ON CONFLICT(term,uid) DO UPDATE SET label=excluded.label, kind=excluded.kind,
                note=excluded.note, updated=excluded.updated
        """, (label.casefold(),uid,label,kind,note,now()))
    return {'saved':True}


def ranked_requests(db, uid, offset, size):
    if not can_review_requests(db,uid):
        raise ApiError(403, '无权查看点单榜 / Access restricted.')
    rows = db.execute("""
        SELECT term, min(label) AS label, count(*) AS people, sum(kind='missing') AS missing,
               max(updated) AS updated FROM material_request_votes GROUP BY term
        ORDER BY people DESC, updated DESC, term LIMIT ? OFFSET ?
    """, (size+1,offset)).fetchall()
    items = []
    for row in rows[:size]:
        notes = db.execute("""SELECT note FROM material_request_votes WHERE term=? AND note!=''
            ORDER BY updated DESC, uid DESC LIMIT 3""",(row['term'],))
        items.append({'label':row['label'],'people':row['people'],'missing':row['missing'],
                      'irrelevant':row['people']-row['missing'],'updated':iso(row['updated']),
                      'notes':[n[0] for n in notes]})
    return {'items':items, 'has_more':len(rows)>size}


def add_feedback(db, uid, visitor, data):
    kind = data.get('kind')
    if kind not in ('feedback', 'refund', 'rights', 'privacy'):
        raise ApiError(400, '请选择问题类型 / Choose a support topic.')
    subject, message, contact = (data.get(k, '') for k in ('subject', 'message', 'contact'))
    if not all(isinstance(x, str) for x in (subject, message, contact)):
        raise ApiError(400, '字段无效 / Invalid fields.')
    subject, message, contact = subject.strip(), message.strip(), contact.strip()
    if not (1 <= len(subject) <= 140 and 5 <= len(message) <= 1800 and len(contact) <= 254):
        raise ApiError(400, '请填写标题和详细说明 / Add a subject and details.')
    limit(db, 'support-'+visitor, 8, 3600)
    with write(db):
        reference = 'S-' + secrets.token_hex(6).upper()
        db.execute('INSERT INTO feedback(reference,kind,subject,message,contact,uid,created) VALUES(?,?,?,?,?,?,?)',
                   (reference, kind, subject, message, contact, uid, now()))
    return {'reference': reference, 'status': 'received'}


def query_window(db, end):
    start = end - timedelta(days=6)
    boost = end - timedelta(days=1)
    # One person gets one vote per term across this window, with extra weight for recent interest.
    rows = db.execute("""
        WITH audience AS (
          SELECT query,visitor,MAX(day) last_day FROM search_activity
          WHERE query!='' AND day BETWEEN ? AND ? GROUP BY query,visitor)
        SELECT query, COUNT(*) people,
          SUM(CASE WHEN last_day>=? THEN 2 ELSE 1 END) score
        FROM audience GROUP BY query ORDER BY score DESC, people DESC, query
    """, (str(start), str(end), str(boost)))
    return [dict(tag=r['query'], count=r['people'], score=r['score']) for r in rows]


def trending(db, catalog):
    today = datetime.now(timezone.utc).date()
    tags = query_window(db, today)
    previous = {tag['tag']:i for i,tag in enumerate(query_window(db,today-timedelta(days=1)))}
    first = {r['query']:r['since'] for r in db.execute("SELECT query,MIN(day) since FROM search_activity WHERE query!='' GROUP BY query")}
    for i, entry in enumerate(tags):
        old = previous.get(entry['tag'])
        entry.update(rank_change=(old-i) if old is not None else None,
                     new_entry=old is None, first_seen=first[entry['tag']])
    start = str(today - timedelta(days=6))
    fresh = [t for t in tags if t['first_seen'] >= start]
    fresh.sort(key=lambda t:(t['first_seen'],t['score']), reverse=True)
    scores = db.execute("""
        SELECT item, SUM(CASE action WHEN 'download' THEN 3 WHEN 'copy' THEN 3 WHEN 'favorite' THEN 2 ELSE 1 END) score
        FROM media_activity WHERE day>=? GROUP BY item ORDER BY score DESC,item LIMIT 50
    """, (start,))
    by_id = {i['id']:i for i in catalog}
    return {'tags':tags[:60], 'rising':fresh[:24], 'items':[dict(by_id[r['item']],score=r['score']) for r in scores if r['item'] in by_id],
            'updated_at':iso(now()), 'window_start':start, 'window_end':str(today)}
