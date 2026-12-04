"""Reconcile the local category cards with saved source pages and byte-identical files.

Run from any working directory. Only the timestamped QA report in this directory
is replaced. The running inventories and queues are opened read-only.
"""
from contextlib import closing
from datetime import datetime
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

from PIL import Image

HERE = Path(__file__).resolve().parent
SYNC = HERE.parent
ROOT = SYNC.parent.parent
sys.path.insert(0, str(ROOT))

import source_categories
import studio


def read_database(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True))


def freeze(directory):
    """The source browser may add another page while the audit is decoding files."""
    sync = directory / 'demo-sync'
    sync.mkdir()
    for source, target in (
        (SYNC.parent / 'reference-demo.sqlite3', directory / 'reference-demo.sqlite3'),
        (SYNC / 'site-inventory.sqlite', sync / 'site-inventory.sqlite'),
        (SYNC / 'media-cache.sqlite', sync / 'media-cache.sqlite'),
    ):
        with read_database(source) as live, closing(sqlite3.connect(target)) as snapshot:
            live.backup(snapshot)
    (sync / 'visible').symlink_to(SYNC / 'visible', target_is_directory=True)
    os.environ['MOODISLE_LOCAL_DEMO'] = '1'
    os.environ['MOODISLE_DEMO_CATALOG'] = str(directory / 'reference-demo.sqlite3')
    return sync


def archive(db, visible, url, empty_first):
    legacy = {}
    if '/zh/' in url:
        for name in ('category-first-page.json', 'category-second-page.json'):
            groups = json.loads((visible / name).read_text(encoding='utf-8'))
            group = next((g for g in groups if g['url'] == url), None)
            if group:
                for card in group['cards']:
                    legacy[card['position']] = (card['href'].rsplit('/', 1)[-1][:12], card['title'])
    else:
        # The first English index captured ordered IDs before per-locale titles were stored.
        legacy = {pos: (sid, None) for pos, sid in db.execute(
            'SELECT position,source_id FROM memberships WHERE collection_url=? AND position>0 ORDER BY position',
            (url,))}
    current, captures = {}, []
    terminal = None
    for (filename,) in db.execute(
            'SELECT manifest FROM category_page_captures WHERE collection_url=? ORDER BY start_position', (url,)):
        batch = json.loads((visible.parent / filename).read_text(encoding='utf-8'))
        first, last = batch['start_position'], batch['end_position']
        if batch['collection_url'] != url or len(batch['cards']) != last - first + 1:
            raise ValueError(f'Invalid captured page {filename}')
        for position, card in enumerate(batch['cards'], first):
            if position != card['position']:
                raise ValueError(f'Invalid position {position} in {filename}')
            current[position] = (card['source_id'], card['title'])
        if batch['terminal']:
            if not batch.get('terminal_evidence'):
                raise ValueError(f'Final page has no evidence in {filename}')
            terminal = last
        captures.append(dict(page=batch['page_number'], first=first, last=last,
                             terminal=batch['terminal'], terminal_basis=batch.get('terminal_basis'),
                             source_total=batch.get('source_total'), observed_at=batch['observed_at'],
                             manifest=filename))
    if captures:
        changed = next((p for p in sorted(current) if p in legacy and legacy[p][0] != current[p][0]), None)
        legacy = {p: card for p, card in legacy.items() if '/zh/' in url and (changed is None or p < changed)}
    elif empty_first and '/zh/' in url and not legacy:
        terminal = 0
    return {p: card for p, card in (legacy | current).items() if terminal is None or p <= terminal}, captures, terminal


@lru_cache(maxsize=None)
def check_file(src, sha):
    if not src or not sha or not src.startswith('/assets/'):
        return None
    path = (ROOT / 'public' / src.lstrip('/')).resolve()
    if not path.is_relative_to(ROOT / 'public/assets') or not path.is_file():
        return None
    with path.open('rb') as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
        if digest.hexdigest() != sha:
            return None
        stream.seek(0)
        try:
            with Image.open(stream) as image:
                image.load()
                return sha, image.size
        except (OSError, ValueError, Image.DecompressionBombError):
            return None


def check_collection(slug, lang, library, media, source, captures, terminal):
    page = source_categories.collection(slug, lang, 0, len(source) + 1)
    if not page:
        raise ValueError(f'{lang}/{slug} has no source listing')
    cards = page['items']
    progress = page['progress']
    if [c['source_position'] for c in cards] != sorted(source):
        raise ValueError(f'{lang}/{slug} positions differ from the archive')
    files = set()
    count = 0
    for card in cards:
        pos = card['source_position']
        sid, name = source[pos]
        if card['source_slot_id'] != sid or (name and card['title'] != name):
            raise ValueError(f'{lang}/{slug} card {pos} differs from the archive')
        item = library.get(sid, {})
        file = None
        if item.get('reference_match') == 'identical-bytes' and item.get('asset_sha256') == item.get('reference_sha256'):
            file = check_file(item.get('src'), item.get('reference_sha256'))
        if not file and sid in media:
            file = check_file(*media[sid])
        if bool(file) != (card['slot_state'] == 'original'):
            raise ValueError(f'{lang}/{slug} original-file state differs at {pos} ({sid})')
        if file:
            sha, size = file
            if (card.get('width'), card.get('height')) != size:
                raise ValueError(f'{lang}/{slug} original dimensions differ at {pos} ({sid})')
            count += 1
            files.add(sha)
    if (count, len(files), terminal) != (progress['originals_cached'], progress['unique_files'],
                                         progress['terminal_position']):
        raise ValueError(f'{lang}/{slug} original-file totals or terminal boundary differ')
    total_reports = [s for s in captures if isinstance(s['source_total'], int)]
    most_recent = max(total_reports, key=lambda s: (s['observed_at'], s['first']), default={})
    if (progress['source_total'], progress['source_total_observed_at']) != (
            most_recent.get('source_total'), most_recent.get('observed_at')):
        raise ValueError(f'{lang}/{slug} source-reported total differs from the saved response')
    return dict(progress, captures=captures)


def main():
    categories = {}
    with TemporaryDirectory(prefix='category-audit-') as tmp:
        sync = freeze(Path(tmp))
        visible = sync / 'visible'
        orders = json.loads((visible / 'demo-page-order.json').read_text(encoding='utf-8'))
        library = studio.catalog_ids(studio.catalog_version())
        with read_database(sync / 'media-cache.sqlite') as db:
            files = {sid: (src, sha) for sid, src, sha in db.execute(
                """SELECT source_id,used_path,reference_sha256 FROM media
                   WHERE state='complete' AND asset_sha256=reference_sha256""")}
        with read_database(sync / 'site-inventory.sqlite') as db:
            for lang, prefix in (('zh', '/zh'), ('en', '')):
                for slug, positions in orders.items():
                    url = f'https://memecub.com{prefix}/c/{slug}'
                    raw = archive(db, visible, url, positions == [])
                    categories[f'{lang}/{slug}'] = check_collection(slug, lang, library, files, *raw)
    report = dict(checked_at=datetime.now().astimezone().isoformat(timespec='seconds'),
                  scope='Saved page observations, ordered slots and byte-identical decodable local files. Locale counts overlap.',
                  categories=categories)
    with NamedTemporaryFile('w', encoding='utf-8', dir=HERE, suffix='.tmp', delete=False) as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
        out.write('\n')
    Path(out.name).replace(HERE / 'category-completeness.json')
    print(f'Checked {len(categories)} category listings and wrote {HERE / "category-completeness.json"}')


if __name__ == '__main__':
    main()
