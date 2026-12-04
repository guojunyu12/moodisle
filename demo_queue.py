"""Prioritize already indexed public pages and originals when opened in the local web demo."""
import re
import sqlite3
import time
from contextlib import closing
from urllib.parse import quote

from studio import demo_path


def category_members(term, lang):
    """Return source IDs with their earliest actual slot; the media worker can be offline."""
    library = demo_path()
    if not library or not re.fullmatch('[a-z0-9-]{1,80}', term or ''):
        return {}, False
    inventory = library.parent / 'demo-sync' / 'site-inventory.sqlite'
    url = 'https://memecub.com' + ('' if lang == 'en' else '/zh') + '/c/' + term
    try:
        with closing(sqlite3.connect(inventory.resolve().as_uri()+'?mode=ro', uri=True, timeout=.3)) as db:
            db.execute('BEGIN')
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='category_page_captures'").fetchone():
                capture = db.execute('SELECT max(terminal) FROM category_page_captures WHERE collection_url=?', (url,)).fetchone()
                if capture[0] is not None:
                    ranks = dict(db.execute('SELECT source_id,min(position) FROM category_page_cards WHERE collection_url=? GROUP BY source_id', (url,)))
                    return ranks, bool(capture[0])
            return dict(db.execute("SELECT source_id,min(position) FROM memberships WHERE collection_url=? "
                                   "AND position IS NOT NULL GROUP BY source_id", (url,))), False
    except sqlite3.Error:
        return {}, False


def catalog_ranks(members, by_id):
    """Several source IDs can name a single original file in the local catalog."""
    ranks = {}
    for source_id, position in members.items():
        card = by_id.get(source_id)
        if card and card.get('reference_match') in ('identical-bytes','identical-pixels'):
            rank = position if position is not None else float('inf')
            ranks[card['id']] = min(rank, ranks.get(card['id'],rank))
    return ranks


def lookup(kind, term, *, prioritize=False, lang='zh'):
    path = demo_path()
    if not path or kind not in ('tag', 'detail') or not term:
        return None
    folder = path.parent / 'demo-sync'
    inventory = folder / 'site-inventory.sqlite'
    if not inventory.is_file():
        return None
    mode = 'rw' if prioritize else 'ro'
    state = 'queued'
    members = {}
    try:
        with closing(sqlite3.connect(inventory.resolve().as_uri() + '?mode=' + mode, uri=True, timeout=.3)) as db:
            if kind == 'detail':
                if not re.fullmatch(r'[a-z0-9]{12}(?:-[\w.-]+)?', term):
                    return None
                record = db.execute('SELECT source_id,slug,page_url,title FROM items WHERE source_id=?', (term[:12],)).fetchone()
                if not record or term not in (record[0], record[1]):
                    return None
                url, title = record[2], record[3] or record[1]
                targets = {record[0]:1}
                page = db.execute("SELECT state FROM pages WHERE url=?", (url,)).fetchone()
                if page and page[0] in ('gone', 'no-metadata', 'robots'):
                    state = 'gone' if page[0] == 'gone' else 'unavailable'
            else:
                ref = 'https://memecub.com'
                suffix = '/tag/' + quote(term, safe='')
                wanted = ref+('/zh' if lang != 'en' else '')+suffix
                urls = (ref+'/zh'+suffix, ref+suffix, wanted)
                page = db.execute("SELECT url,state FROM pages WHERE kind='tag' AND url IN (?,?) ORDER BY (url=?) DESC LIMIT 1", urls).fetchone()
                if not page and any('a' <= c <= 'z' for c in term.lower()):
                    page = db.execute("SELECT url,state FROM pages WHERE kind='tag' AND url COLLATE NOCASE IN (?,?) "
                                      "ORDER BY (url=? COLLATE NOCASE) DESC LIMIT 1", urls).fetchone()
                if not page:
                    return None
                url, title = page[0], term
                rank_query = ("SELECT source_id,position FROM memberships WHERE collection_url=? "
                              "ORDER BY position IS NULL,position,source_id")
                members = dict(db.execute(rank_query, (url,)))
                if page[1] == 'locale-covered':
                    alternate = db.execute("SELECT zh_page FROM listing_alternates WHERE en_page=?", (url,)).fetchone()
                    if alternate:
                        for sid,position in db.execute(rank_query, alternate):
                            if members.get(sid) is None:
                                members[sid] = position
                targets = {sid:position for sid,position in members.items() if position is not None}
                if not members and page[1] in ('gone','no-metadata','robots'):
                    state = 'unavailable'
            if prioritize:
                with db:
                    db.execute("UPDATE pages SET priority=-10 WHERE url=? AND priority>-10 AND state IN ('queued','retry')", (url,))
    except sqlite3.Error:
        return None
    ledger = folder / 'media-cache.sqlite'
    if ledger.is_file() and (kind == 'detail' or (prioritize and targets)):
        try:
            with closing(sqlite3.connect(ledger.resolve().as_uri()+'?mode='+mode, uri=True, timeout=.3)) as db, db:
                if kind == 'detail':
                    media = db.execute("SELECT state FROM media WHERE source_id=?", (record[0],)).fetchone()
                    if media and media[0] in ('gone', 'unsupported'):
                        state = 'gone' if media[0] == 'gone' else 'unavailable'
                if prioritize and state == 'queued':
                    db.executemany("INSERT INTO demand(source_id,requested_at) SELECT ?,? WHERE NOT EXISTS "
                                   "(SELECT 1 FROM media WHERE source_id=? AND state IN ('complete','unsupported','gone')) "
                                   "ON CONFLICT(source_id) DO UPDATE SET requested_at=excluded.requested_at",
                                   [(sid, time.time(), sid) for sid in list(targets)[:48]])
        except sqlite3.Error:
            pass  # A temporarily busy worker does not interrupt a web page.
    return {'url':url,'title':title,'positions':targets,'members':members,'state':state}
