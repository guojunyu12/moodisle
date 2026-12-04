from contextlib import ExitStack, closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import source_categories as shelf


class SourceCategoryTests(unittest.TestCase):
    url = 'https://memecub.com/zh/c/objects'

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.dir = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.db = self.dir / 'site-inventory.sqlite'
        stack.enter_context(patch.object(shelf, 'folder', return_value=self.dir))
        stack.enter_context(patch.object(shelf.studio, 'catalog_version', return_value=()))
        stack.enter_context(patch.object(shelf, 'PUBLIC', self.dir))
        stack.enter_context(patch('source_guides.PUBLIC', self.dir))
        preview = '/assets/preview.webp'
        stack.enter_context(patch.object(shelf, 'thumbnail',
                                side_effect=lambda url: preview if url == 'example-thumb' else None))
        assets = self.dir / 'assets'
        assets.mkdir()
        self.file = assets / 'real.png'
        Image.new('RGB', (3, 7), 'green').save(self.file)
        Image.new('RGB', (2, 2), 'red').save(self.dir / preview.lstrip('/'))
        self.sha = hashlib.sha256(self.file.read_bytes()).hexdigest()
        item = {'id': 'one-actual-file', 'src': '/assets/real.png',
                'reference_match': 'identical-bytes', 'asset_sha256': self.sha, 'reference_sha256': self.sha}
        stack.enter_context(patch.object(shelf.studio, 'catalog_ids',
                                        return_value={'aaaaaaaaaaaa': item, 'bbbbbbbbbbbb': item}))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript('''
                CREATE TABLE memberships(collection_url,collection_type,position,source_id);
                CREATE TABLE items(source_id PRIMARY KEY,title,thumbnail_url,image_url,width,height);
                CREATE TABLE pages(url,http_status);
                CREATE TABLE category_page_captures(collection_url,start_position,end_position,terminal);
                CREATE TABLE category_page_cards(collection_url,position,source_id,title,thumbnail_url,
                                                 original_url,width,height);
            ''')
            for pos, sid in enumerate(('aaaaaaaaaaaa', 'bbbbbbbbbbbb', 'cccccccccccc', 'dddddddddddd'), 1):
                db.execute('INSERT INTO memberships VALUES(?,?,?,?)', (self.url, 'category', pos, sid))
                base = 'https://gpic.code-nav.cn/memecub/public/'
                # A thumbnail saved in the original field remains a thumbnail.
                image_url = base + (sid + '.png' if pos < 4 else 'thumb/' + sid + '.webp')
                db.execute('INSERT INTO items VALUES(?,?,?,?,?,?)', (sid, 'Detail ' + sid,
                            'example-thumb' if pos == 3 else None, image_url, None, None))
        visible = self.dir / 'visible'
        visible.mkdir()
        (visible / 'category-first-page.json').write_text(json.dumps([{'url': self.url, 'cards': [
            {'position': 1, 'href': 'https://memecub.com/zh/meme/aaaaaaaaaaaa', 'title': 'Card title'}]}]))

    def test_verified_bytes_dimensions_and_distinct_files(self):
        first = shelf.collection('objects', 'zh', 0, 2)
        second = shelf.collection('objects', 'zh', first['next_offset'], 2, include_progress=False)
        self.assertTrue(first['has_more'])
        self.assertFalse(second['has_more'])
        self.assertEqual((first['total'], second['next_offset']), (4, 4))
        self.assertEqual([i['title'] for i in first['items']], ['Card title', 'Detail bbbbbbbbbbbb'])
        self.assertEqual([i['source_slot_id'] for i in first['items']], ['aaaaaaaaaaaa', 'bbbbbbbbbbbb'])
        self.assertEqual([i['src'] for i in first['items']], ['/assets/real.png', '/assets/real.png'])
        self.assertTrue(all((i['width'], i['height']) == (3, 7) for i in first['items']))
        self.assertEqual([i['slot_state'] for i in second['items']], ['thumbnail', 'pending'])
        self.assertEqual([i['src'] for i in second['items']], ['/assets/preview.webp', None])
        self.assertFalse(any(i['slot_actions'] for i in second['items']))
        self.assertNotIn('progress', second)
        self.assertEqual(first['progress'], dict(recorded=4, highest_position=4, originals_located=3,
                        originals_cached=2, unique_files=1, thumbnails_only=1, pixel_previews=0, pending=1,
                        observed_titles=1, known_dimensions=2, terminal=False, terminal_position=None, missing_positions=0,
                        source_total=None, source_total_observed_at=None, terminal_basis=None,
                        complete=False))
        # A different but still decodable image at a valid path must not count.
        Image.new('RGB', (3, 7), 'red').save(self.file)
        self.assertEqual(shelf.collection('objects', 'zh', 0, 2)['progress']['originals_cached'], 0)
        (self.dir / 'assets/preview.webp').write_bytes(b'broken preview')
        self.assertEqual(shelf.collection('objects', 'zh', 0, 2)['progress']['thumbnails_only'], 0)

    def test_arbitrary_order_gaps_terminal_and_duplicated_source(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('INSERT INTO category_page_captures VALUES(?,1,4,0)', (self.url,))
            db.execute('INSERT INTO category_page_captures VALUES(?,121,122,1)', (self.url,))
            for pos, sid in ((3, 'cccccccccccc'), (4, 'dddddddddddd')):
                db.execute('INSERT INTO category_page_cards VALUES(?,?,?,?,?,?,?,?)',
                           (self.url, pos, sid, 'Exact ' + str(pos), None, None, None, None))
            for pos in (2, 121, 122, 123):
                db.execute('INSERT INTO category_page_cards VALUES(?,?,?,?,?,?,?,?)',
                           (self.url, pos, 'aaaaaaaaaaaa', 'Exact ' + str(pos), None, None, 3, 7))
        middle = shelf.collection('objects', 'zh', 120, 1)
        self.assertEqual((middle['items'][0]['title'], middle['next_offset'], middle['total']),
                         ('Exact 121', 121, 6))
        self.assertTrue(middle['has_more'])
        last = shelf.collection('objects', 'zh', 121, 36)
        self.assertEqual([i['source_position'] for i in last['items']], [122])
        self.assertFalse(last['has_more'])

        self.assertTrue(last['progress']['terminal'])
        self.assertEqual(last['progress']['missing_positions'], 116)
        self.assertFalse(last['progress']['complete'])
        self.assertEqual(last['progress']['originals_cached'], 4)
        self.assertEqual(last['progress']['unique_files'], 1)
        self.assertEqual(shelf.collection('objects', 'zh', 555, 36)['items'], [])
        self.assertEqual(shelf.collection('objects', 'zh', 0, 2)['items'][1]['title'], 'Exact 2')

    def test_an_observed_empty_final_click_can_be_replayed(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('INSERT INTO category_page_captures VALUES(?,1,1,0)', (self.url,))
            db.execute('INSERT INTO category_page_cards VALUES(?,1,?,?,?,?,?,?)',
                       (self.url, 'aaaaaaaaaaaa', 'Last card', None, None, 3, 7))
            db.execute('INSERT INTO category_page_captures VALUES(?,2,1,1)', (self.url,))
        last_card = shelf.collection('objects', 'zh', 0, 48, source_page=True)
        self.assertTrue(last_card['has_more'])
        last_click = shelf.collection('objects', 'zh', last_card['next_offset'], 36, source_page=True)
        self.assertEqual(last_click['items'], [])
        self.assertFalse(last_click['has_more'])

    def test_known_empty_unknown_empty_and_disabled_demo(self):
        english = self.url.replace('/zh/', '/')
        empty = 'https://memecub.com/zh/c/classic-art'
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('INSERT INTO pages VALUES(?,200)', (english,))
            db.execute('INSERT INTO category_page_captures VALUES(?,1,0,1)', (empty,))
        progressed = shelf.collection('classic-art', 'zh', 0, 48)['progress']
        self.assertTrue(progressed['complete'])
        self.assertEqual(progressed['terminal_position'], 0)
        self.assertFalse(shelf.collection('objects', 'en', 0, 48)['progress']['terminal'])
        self.assertIsNone(shelf.collection('unobserved', 'en', 0, 48))
        with patch.object(shelf, 'folder', return_value=None):
            self.assertIsNone(shelf.collection('objects', 'zh', 0, 48))

    def test_new_order_rejects_stale_membership_offsets(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('INSERT INTO category_page_captures VALUES(?,1,1,0)', (self.url,))
            db.execute('INSERT INTO category_page_cards VALUES(?,1,?,?,?,?,?,?)',
                       (self.url, 'cccccccccccc', 'New first card', None, None, None, None))
        result = shelf.collection('objects', 'zh', 0, 48)
        self.assertEqual([(r['source_position'], r['title']) for r in result['items']], [(1, 'New first card')])
        self.assertFalse(result['progress']['terminal'])

    def test_large_gallery_can_render_before_its_full_file_count(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('INSERT INTO category_page_captures VALUES(?,1,1001,1)', (self.url,))
            db.executemany('INSERT INTO category_page_cards VALUES(?,?,?,?,?,?,?,?)',
                           ((self.url, pos, 'aaaaaaaaaaaa', 'Repeated file', None, None, 3, 7)
                            for pos in range(1, 1002)))
        first = shelf.collection('objects', 'zh', 0, 48, include_progress='auto')
        self.assertTrue(first['progress_deferred'])
        self.assertEqual(len(first['items']), 48)
        self.assertNotIn('progress', first)
        full = shelf.collection('objects', 'zh', 0, 1)['progress']
        self.assertTrue(full['complete'])
        self.assertEqual((full['originals_cached'], full['unique_files']), (1001, 1))

    def test_short_nonterminal_source_batch_does_not_take_cards_from_next_click(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            for low, high, terminal in ((1, 48, 0), (49, 84, 0), (85, 86, 0), (87, 91, 1)):
                db.execute('INSERT INTO category_page_captures VALUES(?,?,?,?)', (self.url, low, high, terminal))
                db.executemany('INSERT INTO category_page_cards VALUES(?,?,?,?,?,?,?,?)',
                               ((self.url, pos, 'aaaaaaaaaaaa', str(pos), None, None, 3, 7)
                                for pos in range(low, high + 1)))
        third = shelf.collection('objects', 'zh', 84, 36, False, source_page=True)
        self.assertEqual([c['source_position'] for c in third['items']], [85, 86])
        self.assertTrue(third['has_more'])
        self.assertEqual(third['next_offset'], 86)
        last = shelf.collection('objects', 'zh', third['next_offset'], 36, False, source_page=True)
        self.assertEqual([c['source_position'] for c in last['items']], list(range(87, 92)))
        self.assertFalse(last['has_more'])

    def test_completed_ledger_requires_expected_hash_and_decoding(self):
        with closing(sqlite3.connect(self.dir / 'media-cache.sqlite')) as db, db:
            db.execute('CREATE TABLE media(source_id,state,used_path,asset_sha256,reference_sha256,image_url)')
            db.execute("INSERT INTO media VALUES(?,'complete',?,?,?,NULL)",
                       ('dddddddddddd', '/assets/real.png', self.sha, self.sha))
        result = shelf.collection('objects', 'zh', 3, 1)
        self.assertEqual(result['items'][0]['slot_state'], 'original')
        self.assertFalse(result['items'][0]['slot_actions'])
        self.file.write_bytes(b'not a real picture')
        result = shelf.collection('objects', 'zh', 3, 1)
        self.assertEqual(result['items'][0]['slot_state'], 'pending')

    def test_only_exact_bytes_count_as_cached_originals(self):
        row = shelf.studio.catalog_ids(())['aaaaaaaaaaaa']
        row['reference_sha256'] = '0' * 64
        self.assertEqual(shelf.collection('objects', 'zh', 0, 2)['progress']['originals_cached'], 0)
        row['reference_match'] = 'identical-pixels'
        result = shelf.collection('objects', 'zh', 0, 2)
        self.assertEqual(result['progress']['originals_cached'], 0)
        self.assertEqual(result['progress']['pixel_previews'], 2)
        self.assertFalse(any(card['slot_actions'] for card in result['items']))

    def test_current_source_total_can_shrink_without_marking_originals_complete(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript('''ALTER TABLE category_page_captures ADD COLUMN observed_at TEXT;
                CREATE TABLE category_page_evidence(collection_url,start_position,source_total,button_visible,basis);''')
            for start, end, terminal, day, total in ((1, 2, 0, '2026-11-25', 160), (3, 4, 0, '2026-11-26', None),
                                                    (5, 4, 1, '2026-11-27', 4)):
                db.execute('INSERT INTO category_page_captures VALUES(?,?,?,?,?)', (self.url, start, end, terminal, day))
                db.execute('INSERT INTO category_page_evidence VALUES(?,?,?,1,?)',
                           (self.url, start, total, 'source-total' if terminal else None))
            for pos, sid in enumerate(('aaaaaaaaaaaa', 'bbbbbbbbbbbb', 'cccccccccccc', 'dddddddddddd'), 1):
                db.execute('INSERT INTO category_page_cards VALUES(?,?,?,?,?,?,?,?)',
                           (self.url, pos, sid, 'Observed title', None, None, None, None))
        page = shelf.collection('objects', 'zh', 2, 36, source_page=True)
        self.assertEqual(page['source_total'], 4)
        self.assertEqual(page['source_total_observed_at'], '2026-11-27')
        self.assertEqual(page['progress']['terminal_basis'], 'source-total')
        self.assertFalse(page['has_more'])
        self.assertFalse(page['progress']['complete'])
        self.assertEqual(page['progress']['originals_cached'], 2)
