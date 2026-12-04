import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import demo_queue


class DemoQueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        library = Path(tmp.name) / 'catalog.sqlite'
        demo = patch.object(demo_queue, 'demo_path', return_value=library)
        demo.start()
        self.addCleanup(demo.stop)
        folder = library.parent / 'demo-sync'
        folder.mkdir()
        self.inv = sqlite3.connect(folder / 'site-inventory.sqlite')
        self.media = sqlite3.connect(folder / 'media-cache.sqlite')
        self.addCleanup(self.inv.close)
        self.addCleanup(self.media.close)
        self.inv.executescript("""
            CREATE TABLE items(source_id,slug,page_url,title);
            CREATE TABLE pages(url,kind,state,priority);
            CREATE TABLE memberships(collection_url,source_id,position);
            CREATE TABLE listing_alternates(zh_page,en_page);
        """)
        self.media.executescript("""
            CREATE TABLE media(source_id,state);
            CREATE TABLE demand(source_id PRIMARY KEY,requested_at);
        """)

    def test_detail_promotes_exact_known_item_and_stops_on_invalid_original(self):
        sid = '00abcdef1234'
        url = 'https://memecub.com/zh/meme/' + sid + '-whale'
        with self.inv:
            self.inv.execute("INSERT INTO items VALUES(?,?,?,?)", (sid,sid+'-whale',url,'鲸鱼'))
            self.inv.execute("INSERT INTO pages VALUES(?,'detail','queued',9)", (url,))
        self.assertIsNone(demo_queue.lookup('detail',sid+'-wrong',prioritize=True))
        self.assertEqual(demo_queue.lookup('detail',sid,prioritize=True)['state'], 'queued')
        self.assertEqual(self.inv.execute('SELECT priority FROM pages').fetchone()[0], -10)
        self.assertEqual(self.media.execute('SELECT source_id FROM demand').fetchone()[0], sid)
        with self.media:
            self.media.execute('DELETE FROM demand')
            self.media.execute("INSERT INTO media VALUES(?,'unsupported')", (sid,))
        self.assertEqual(demo_queue.lookup('detail',sid,prioritize=True)['state'], 'unavailable')
        self.assertEqual(self.media.execute('SELECT COUNT(*) FROM demand').fetchone()[0], 0)

    def test_english_equivalent_uses_confirmed_chinese_positions(self):
        zh = 'https://memecub.com/zh/tag/AI'
        en = 'https://memecub.com/tag/AI'
        with self.inv:
            self.inv.executemany("INSERT INTO pages VALUES(?,'tag',?,2)", [(zh,'done'),(en,'locale-covered')])
            self.inv.execute('INSERT INTO listing_alternates VALUES(?,?)', (zh,en))
            self.inv.executemany('INSERT INTO memberships VALUES(?,?,?)', [(zh,'visible',1),(zh,'detail-only',None)])
        result = demo_queue.lookup('tag','ai',lang='en')
        self.assertEqual((result['url'],result['positions']), (en,{'visible':1}))

    def test_new_category_pages_update_verified_order_while_downloads_are_paused(self):
        url='https://memecub.com/zh/c/activities'
        with self.inv:
            self.inv.execute('INSERT INTO memberships VALUES(?,?,?)',(url,'old',1))
        self.assertEqual(demo_queue.category_members('activities','zh'),({'old':1},False))
        self.inv.executescript('''CREATE TABLE category_page_captures(collection_url,terminal);
            CREATE TABLE category_page_cards(collection_url,source_id,position);''')
        with self.inv:
            self.inv.execute('INSERT INTO category_page_captures VALUES(?,1)',(url,))
            self.inv.executemany('INSERT INTO category_page_cards VALUES(?,?,?)',[
                (url,'original',85),(url,'alias',90),(url,'original',105),(url,'not-saved',86)])
        members,terminal=demo_queue.category_members('activities','zh')
        self.assertTrue(terminal)
        self.assertEqual(members,{'original':85,'alias':90,'not-saved':86})
        card={'id':'local-file','reference_match':'identical-bytes'}
        self.assertEqual(demo_queue.catalog_ranks(members,{'original':card,'alias':card}), {'local-file':85})
        self.assertEqual(demo_queue.category_members('activities','en'),({},False))
