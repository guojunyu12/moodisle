"""Read the local demo's public guide index and its cached illustrations."""
from contextlib import closing
from functools import lru_cache
import json
from pathlib import PurePosixPath
import sqlite3
import time
from urllib.parse import quote, unquote, urlsplit

import studio
from storage import PUBLIC

ORIGIN = 'https://memecub.com'


def folder():
    catalog = studio.demo_path()
    return catalog.parent / 'demo-sync' if catalog else None


def connect(file, write=False):
    mode = 'rw' if write else 'ro'
    return closing(sqlite3.connect(file.resolve().as_uri() + '?mode=' + mode, uri=True, timeout=.4))


def prefix(lang):
    return ORIGIN + ('/zh' if lang == 'zh' else '') + '/guides/'


def index(lang):
    target = folder()
    if not target:
        return {'items': [], 'indexed': 0, 'known': 0}
    start = prefix(lang)
    items = []
    try:
        with connect(target / 'site-inventory.sqlite') as db:
            for url, title, section, position in db.execute('''
                SELECT p.url,i.title,i.section,i.position FROM pages p
                LEFT JOIN guide_index i ON i.guide_url=p.url
                WHERE p.kind='guide' AND p.url>=? AND p.url<?
                ORDER BY i.position IS NULL,i.position,p.url''', (start, start + '\uffff')):
                items.append({'slug': unquote(urlsplit(url).path.rsplit('/',1)[-1]), 'title': title,
                              'section': section or 'unindexed', 'position': position})
    except sqlite3.Error:
        pass
    return {'items': items, 'known': len(items), 'indexed': sum(row['position'] is not None for row in items)}


def local_file(src):
    if not src or not src.startswith('/assets/') or '..' in PurePosixPath(src).parts:
        return None
    file = PUBLIC / src.lstrip('/')
    return src if file.is_file() and file.stat().st_size else None


@lru_cache(maxsize=2)
def _thumbnail_map(path, version):
    rows = json.loads(path.read_text(encoding='utf-8'))
    return {row['reference_thumbnail']: row['src'] for row in rows if row.get('reference_thumbnail') and row.get('src')}


def thumbnail(url):
    path = PUBLIC / 'assets/demo-reference/topics.json'
    if not url or not path.is_file():
        return None
    return local_file(_thumbnail_map(path, path.stat().st_mtime_ns).get(url))


def metadata(lang, slug):
    target = folder()
    if not target or not slug or len(slug)>330 or '/' in slug or slug in ('.','..'):
        return None
    encoded = quote(slug, safe='')
    url = prefix(lang) + encoded
    other = 'en' if lang=='zh' else 'zh'
    try:
        with connect(target / 'site-inventory.sqlite') as db:
            row = db.execute('''SELECT p.url,COALESCE(g.title,i.title),i.section,g.displayed_images
                FROM pages p LEFT JOIN guide_index i ON i.guide_url=p.url LEFT JOIN guides g ON g.url=p.url
                WHERE p.kind='guide' AND p.url=?''', (url,)).fetchone()
            counterpart = row and db.execute("SELECT 1 FROM pages WHERE kind='guide' AND url=?", (prefix(other)+encoded,)).fetchone()
    except sqlite3.Error:
        return None
    if not row:
        return None
    other_index = '/guides' if other=='en' else '/zh/guides'
    return {'slug': slug,'source_url': row[0], 'title': row[1], 'section': row[2],
            'alternate_path': other_index + ('/'+encoded if counterpart else ''),
            'has_counterpart': bool(counterpart),
            'detail_indexed': row[3] is not None, 'image_count': row[3]}


def prioritize(target, url, artwork):
    try:
        with connect(target / 'site-inventory.sqlite', True) as db, db:
            db.executemany("UPDATE pages SET priority=-10 WHERE url=? AND priority>-10 AND state IN ('queued','retry')",
                           [(page,) for page in [url, *(row[2] for row in artwork)]])
        if artwork:
            with connect(target / 'media-cache.sqlite', True) as db, db:
                db.executemany('''INSERT INTO demand(source_id,requested_at) SELECT ?,? WHERE NOT EXISTS
                    (SELECT 1 FROM media WHERE source_id=? AND state='complete')
                    ON CONFLICT(source_id) DO UPDATE SET requested_at=excluded.requested_at''',
                    [(row[1], time.time(), row[1]) for row in artwork])
    except sqlite3.Error:
        pass  # The current cached status remains useful while the worker holds a database lock.


def detail(lang, slug, promote=False):
    info = metadata(lang, slug)
    if not info:
        return None
    target, url = folder(), info['source_url']
    try:
        with connect(target / 'site-inventory.sqlite') as db:
            artwork = list(db.execute('''SELECT position,source_id,detail_url,title,thumbnail_url
                FROM guide_images WHERE guide_url=? ORDER BY position''', (url,)))
    except sqlite3.Error:
        artwork = []
    if promote:
        prioritize(target, url, artwork)
    ids = {row[1] for row in artwork}
    files = {}
    if ids:
        try:
            with connect(target / 'media-cache.sqlite') as db:
                files = dict(db.execute("SELECT source_id,used_path FROM media WHERE state='complete' AND source_id IN ("
                                        + ','.join('?' for _ in ids) + ')', tuple(ids)))
        except sqlite3.Error:
            pass
    images = []
    for pos, sid, page, title, thumb in artwork:
        original = local_file(files.get(sid))
        item = studio.public_item(sid) or {}
        original = original or local_file(item.get('src'))
        src = original or thumbnail(thumb)
        images.append({'position': pos, 'id': sid, 'title': title or item.get('title') or sid,
                       'local_id': item.get('id') or sid, 'source_url': page, 'src': src,
                       'state': 'original' if original else 'thumbnail' if src else 'pending'})
    return {**info, 'images': images}
