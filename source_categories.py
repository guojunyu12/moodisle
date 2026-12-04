"""Read observed category positions and check local artwork without contacting the source site."""
from bisect import bisect_right
from collections import Counter
from functools import lru_cache
import hashlib
import json
import re
import sqlite3
from urllib.parse import urlsplit

from PIL import Image

from source_guides import connect, folder, local_file, thumbnail
from storage import PUBLIC
import studio


@lru_cache(maxsize=4)
def _cards(path, revision):
    entries = json.loads(path.read_text(encoding='utf-8'))
    return {group['url']: {card['position']: card for card in group['cards']} for group in entries}


def _legacy_cards(directory, url):
    result = {}
    for name in ('category-first-page.json', 'category-second-page.json'):
        path = directory / 'visible' / name
        if path.is_file():
            result.update(_cards(path, path.stat().st_mtime_ns).get(url, {}))
    return result


def _is_original(url, key):
    if not url:
        return False
    location = urlsplit(url)
    return (location.scheme == 'https' and location.netloc == 'gpic.code-nav.cn' and
            bool(re.fullmatch(r'/memecub/public/' + re.escape(key) + r'\.(jpe?g|gif|webp|png|avif|svg)',
                              location.path, re.I)))


@lru_cache(maxsize=65536)
def _image(path, size, modified, changed):
    """Read and decode once per file revision, including in-place repairs or replacements."""
    try:
        with path.open('rb') as stream:
            digest = hashlib.sha256()
            for part in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(part)
            stream.seek(0)
            with Image.open(stream) as image:
                image.load()
                return digest.hexdigest(), image.width, image.height
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def local_image(src, expected=None):
    if not local_file(src):
        return None
    path = PUBLIC / src.lstrip('/')
    try:
        stat = path.stat()
        result = _image(path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    except OSError:
        return None
    if result and (not expected or expected == result[0]):
        return result
    return None


def _read(directory, url):
    """Fresh paginated captures override legacy memberships at the same source position."""
    with connect(directory / 'site-inventory.sqlite') as db, db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        old = _legacy_cards(directory, url)
        slots = {}
        for record in db.execute('''SELECT m.position,m.source_id,i.title,i.thumbnail_url,i.image_url,
                                       i.width,i.height FROM memberships m JOIN items i USING(source_id)
                                    WHERE m.collection_url=? AND m.collection_type='category' AND m.position>0
                                    ORDER BY m.position,m.source_id''', (url,)):
            row = dict(record)
            pos = row['position']
            item_id = row['source_id']
            seen = old.get(pos, {})
            if seen:
                if urlsplit(seen['href']).path.rsplit('/', 1)[-1][:12] != item_id:
                    continue
                row.update(card_title=seen.get('title'), thumbnail_url=seen.get('thumbnail') or row['thumbnail_url'])
            elif pos in slots:
                # Conflicting legacy memberships cannot establish which item occupied the spot.
                slots[pos] = None
                continue
            slots[pos] = row
        slots = {pos: row for pos, row in slots.items() if row}
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        captures = []
        if {'category_page_captures', 'category_page_cards'} <= tables:
            captures = list(db.execute('''SELECT start_position,end_position,terminal
                                          FROM category_page_captures WHERE collection_url=?
                                          ORDER BY start_position''', (url,)))
            current_slots = {}
            for card in db.execute('''SELECT c.position,c.source_id,c.title AS card_title,c.thumbnail_url,
                                         c.original_url,c.width,c.height,i.title AS detail_title,
                                         i.thumbnail_url AS detail_thumbnail,i.image_url,i.width AS detail_width,
                                         i.height AS detail_height
                                      FROM category_page_cards c LEFT JOIN items i USING(source_id)
                                      WHERE c.collection_url=? AND c.position>0 ORDER BY c.position''', (url,)):
                current = dict(card)
                current['title'] = current['detail_title']
                current['width'] = current['width'] or current['detail_width']
                current['height'] = current['height'] or current['detail_height']
                current['thumbnail_url'] = current['thumbnail_url'] or current['detail_thumbnail']
                current_slots[current['position']] = current
            if captures:
                # A reordered source invalidates old offsets beyond the first differing card.
                # Generic membership edges can survive an invalidated capture in the inventory.
                change = min((pos for pos, row in current_slots.items() if pos in old and
                              urlsplit(old[pos]['href']).path.rsplit('/', 1)[-1][:12] != row['source_id']),
                             default=None)
                slots = {pos: row for pos, row in slots.items() if pos in old and
                         (change is None or pos < change)}
            slots.update(current_slots)
        last_page = next((row for row in reversed(captures) if row['terminal'] == 1), None)
        terminal = last_page['end_position'] if last_page else None
        source_total = source_total_at = terminal_basis = None
        if captures and 'category_page_evidence' in tables:
            recent = db.execute('''SELECT e.source_total,c.observed_at FROM category_page_evidence e
                JOIN category_page_captures c USING(collection_url,start_position)
                WHERE e.collection_url=? AND typeof(e.source_total)='integer' AND e.source_total>=0
                ORDER BY c.observed_at DESC,c.start_position DESC LIMIT 1''', (url,)).fetchone()
            if recent:
                source_total, source_total_at = recent
            if last_page:
                reason = db.execute('''SELECT basis FROM category_page_evidence
                                       WHERE collection_url=? AND start_position=?''',
                                    (url, last_page['start_position'])).fetchone()
                terminal_basis = reason[0] if reason else None
        if terminal is not None:
            slots = {pos: row for pos, row in slots.items() if pos <= terminal}
        seen = bool(slots or captures)
        # These old Chinese first-page captures explicitly recorded an empty ItemList.
        original_order = directory / 'visible' / 'demo-page-order.json'
        if not seen and '/zh/c/' in url and original_order.is_file():
            orders = json.loads(original_order.read_text(encoding='utf-8'))
            if orders.get(url.rsplit('/', 1)[-1]) == []:
                terminal, seen = 0, True
        if not seen and 'pages' in tables:
            # An inventory scan without cards is insufficient evidence for a final page.
            seen = bool(db.execute("SELECT 1 FROM pages WHERE url=? AND http_status=200", (url,)).fetchone())
    bounds = [(r['start_position'], r['end_position']) for r in captures]
    return (dict(sorted(slots.items())), terminal, bounds, source_total, source_total_at, terminal_basis) if seen else None


def _saved_files(directory, ids):
    path = directory / 'media-cache.sqlite'
    if not ids or not path.is_file():
        return {}
    saved = {}
    with connect(path) as db:
        db.row_factory = sqlite3.Row
        for start in range(0, len(ids), 400):
            group = ids[start:start + 400]
            placeholders = ','.join('?' for _ in group)
            query = f'''SELECT source_id,used_path,asset_sha256,reference_sha256,image_url FROM media
                        WHERE state='complete' AND source_id IN ({placeholders})'''
            for row in db.execute(query, group):
                saved[row['source_id']] = row
    return saved


def _material(row, lang, catalog, ledger):
    source_id = row['source_id']
    item = catalog.get(source_id) or {}
    full = None
    pixel_preview = None
    info = None
    match = item.get('reference_match')
    if match in ('identical-bytes', 'identical-pixels') and item.get('asset_sha256'):
        info = local_image(item.get('src'), item['asset_sha256'])
        if info and match == 'identical-bytes' and item['asset_sha256'] == item.get('reference_sha256'):
            full = item['src']
        elif info and match == 'identical-pixels':
            pixel_preview = item['src']
        else:
            info = None
    actions = bool(full)
    if not full and ledger and ledger['asset_sha256'] and ledger['asset_sha256'] == ledger['reference_sha256']:
        info = local_image(ledger['used_path'], ledger['asset_sha256'])
        if info:
            full = ledger['used_path']
    original_url = next((v for v in (row.get('original_url'), row.get('image_url'),
                            ledger and ledger['image_url'], item.get('reference_media_url'))
                         if _is_original(v, source_id)), None)
    src = full or pixel_preview
    if not src:
        preview = thumbnail(row.get('thumbnail_url'))
        if preview and local_image(preview):
            src = preview
    title = row.get('card_title') or (item.get('title_en') if lang == 'en' else '') or row.get('title') or source_id
    card = dict(item) if actions else {'id': source_id}
    card.update(title=title, title_en=title, src=src, width=info[1] if info else row['width'],
                height=info[2] if info else row['height'], source_slot_id=source_id, source_position=row['position'],
                source_card_title=bool(row.get('card_title')), original_located=bool(original_url),
                slot_state='original' if full else 'pixel-preview' if pixel_preview else 'thumbnail' if src else 'pending',
                slot_actions=actions)
    return card, info[0] if full else None


def collection(slug, lang, offset, limit, include_progress=True, source_page=False):
    directory = folder()
    if not directory or not re.fullmatch('[a-z0-9-]{1,80}', slug or ''):
        return None
    url = 'https://memecub.com' + ('/zh' if lang == 'zh' else '') + '/c/' + slug
    try:
        observed = _read(directory, url)
        if observed is None:
            return None
        slots, terminal, bounds, source_total, source_total_at, terminal_basis = observed
        positions = list(slots)
        start = bisect_right(positions, offset)
        page = positions[start:start + limit]
        if source_page and page:
            # The source sometimes appends fewer than 36 items and still shows its button.
            # Preserve that click boundary even once later batches are available locally.
            end = next((last for first, last in bounds if first <= page[0] <= last), None)
            if end is not None:
                page = [p for p in page if p <= end]
        deferred = include_progress == 'auto' and len(positions) > 1000
        include_progress = bool(include_progress) and not deferred
        scan = positions if include_progress else page
        ids = list({slots[pos]['source_id'] for pos in scan})
        ledger = _saved_files(directory, ids)
    except (sqlite3.Error, OSError, ValueError):
        return None
    catalog = studio.catalog_ids(studio.catalog_version())
    requested = set(page)
    items = []
    counts = Counter()
    files = set()
    for pos in scan:
        row = slots[pos]
        card, digest = _material(row, lang, catalog, ledger.get(row['source_id']))
        if pos in requested:
            items.append(card)
        if include_progress:
            counts[card['slot_state']] += 1
            counts['located'] += card['original_located']
            counts['observed_titles'] += card['source_card_title']
            counts['dimensions'] += bool(card.get('width') and card.get('height'))
            if digest:
                files.add(digest)
    next_offset = page[-1] if page else offset
    final_empty_click = bool(source_page and page and terminal_basis != 'source-total' and terminal == next_offset
                             and (terminal + 1, terminal) in bounds)
    response = {'items': items, 'total': len(positions), 'next_offset': next_offset,
                'has_more': start + len(page) < len(positions) or final_empty_click, 'recorded_slots': True,
                'source_total': source_total, 'source_total_observed_at': source_total_at}
    if deferred:
        response['progress_deferred'] = True
    if include_progress:
        highest = positions[-1] if positions else 0
        gaps = (terminal if terminal is not None else highest) - len(positions)
        response['progress'] = {'recorded': len(positions), 'highest_position': highest,
                                'originals_located': counts['located'], 'originals_cached': counts['original'],
                                'unique_files': len(files), 'thumbnails_only': counts['thumbnail'],
                                'pixel_previews': counts['pixel-preview'],
                                'pending': counts['pending'], 'observed_titles': counts['observed_titles'],
                                'known_dimensions': counts['dimensions'],
                                'terminal': terminal is not None, 'terminal_position': terminal,
                                'source_total': source_total, 'source_total_observed_at': source_total_at,
                                'terminal_basis': terminal_basis,
                                'missing_positions': gaps, 'complete': terminal is not None and gaps == 0
                                and counts['original'] == len(positions)}
    return response
