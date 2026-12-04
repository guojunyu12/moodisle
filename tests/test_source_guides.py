import json
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from PIL import Image

import source_guides as guides


class SourceGuidesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.sync = root / 'demo-sync'
        self.sync.mkdir()
        self.public = root / 'public'
        covers = self.public / 'assets/demo-reference'
        covers.mkdir(parents=True)
        Image.new('RGB', (3, 2)).save(covers / 'actual.png')
        Image.new('RGB', (2, 2)).save(covers / 'preview.webp')
        (covers / 'topics.json').write_text(json.dumps([{'reference_thumbnail':'https://source.invalid/small.webp','src':'/assets/demo-reference/preview.webp'}]))
        settings = ExitStack()
        self.addCleanup(settings.close)
        settings.enter_context(patch.object(guides.studio, 'demo_path', return_value=root/'reference.sqlite'))
        settings.enter_context(patch.object(guides.studio, 'public_item', return_value=None))
        settings.enter_context(patch.object(guides, 'PUBLIC', self.public))
        self.first = guides.prefix('zh') + quote('第一篇')
        self.second = guides.prefix('zh') + quote('第二篇')
        self.english = guides.prefix('en') + 'first-guide'
        with closing(sqlite3.connect(self.sync/'site-inventory.sqlite')) as db, db:
            db.executescript('''CREATE TABLE pages(url PRIMARY KEY,kind,priority,state);
                CREATE TABLE guide_index(guide_url PRIMARY KEY,title,section,position);
                CREATE TABLE guides(url PRIMARY KEY,title,displayed_images);
                CREATE TABLE guide_images(guide_url,position,source_id,detail_url,title,thumbnail_url);''')
            db.executemany('INSERT INTO pages VALUES(?,?,?,?)', [(u,'guide',5,'queued') for u in (self.second,self.english,self.first)])
            db.executemany('INSERT INTO guide_index VALUES(?,?,?,?)', [(self.second,'第二个标题','howto',2),(self.first,'第一个标题','scene',1),(self.english,'First guide','scene',1)])
            db.execute('INSERT INTO guides VALUES(?,?,?)', (self.first,'第一个标题',3))
            db.executemany('INSERT INTO guide_images VALUES(?,?,?,?,?,?)', [(self.first,pos,id,'https://memecub.com/zh/meme/'+id,id,thumb) for pos,id,thumb in [(2,'thumb','https://source.invalid/small.webp'),(1,'full',None),(3,'absent',None)]])
        with closing(sqlite3.connect(self.sync/'media-cache.sqlite')) as db, db:
            db.executescript('CREATE TABLE media(source_id,state,used_path);CREATE TABLE demand(source_id PRIMARY KEY,requested_at);')
            db.executemany('INSERT INTO media VALUES(?,?,?)',[('full','complete','/assets/demo-reference/actual.png'),('absent','complete','/assets/demo-reference/not-on-disk.png')])

    def test_languages_order_and_registered_only(self):
        self.assertEqual([x['title'] for x in guides.index('zh')['items']], ['第一个标题','第二个标题'])
        self.assertEqual([x['title'] for x in guides.index('en')['items']], ['First guide'])
        info = guides.detail('zh','第二篇',True)
        self.assertFalse(info['detail_indexed'])
        self.assertIsNone(info['image_count'])
        self.assertFalse(info['has_counterpart'])
        self.assertEqual(info['alternate_path'], '/guides')
        self.assertEqual(info['images'], [])
        with closing(sqlite3.connect(self.sync/'site-inventory.sqlite')) as db:
            self.assertEqual(db.execute('SELECT priority FROM pages WHERE url=?',(self.second,)).fetchone()[0], -10)
        self.assertIsNone(guides.detail('en', '第二篇'))

    def test_only_existing_images_are_shown_in_source_order(self):
        info = guides.detail('zh','第一篇',True)
        self.assertEqual([r['state'] for r in info['images']], ['original','thumbnail','pending'])
        self.assertEqual([r['position'] for r in info['images']], [1,2,3])
        self.assertIsNone(info['images'][2]['src'])
        with closing(sqlite3.connect(self.sync/'media-cache.sqlite')) as db:
            self.assertEqual([r[0] for r in db.execute('SELECT source_id FROM demand')], ['thumb'])
        with patch.object(guides.studio, 'demo_path', return_value=None):
            self.assertEqual(guides.index('zh')['items'], [])
            self.assertIsNone(guides.detail('zh','第一篇'))
