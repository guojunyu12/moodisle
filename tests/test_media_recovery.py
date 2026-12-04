import importlib.util
import io
import sqlite3
import tempfile
import unittest
import urllib.error
from contextlib import closing, contextmanager, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT/'data'/'demo-sync'/(name+'.py'))
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded

media = module('media_sync')
inventory = module('inventory')


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.folder = root/'public'/'assets'/'demo-reference'
        self.folder.mkdir(parents=True)
        self.right = 'zzzzzzzzzzzz'
        self.other = 'aaaaaaaaaaaa'
        self.page = 'https://memecub.com/zh/c/animals-nature'
        self.url = 'https://gpic.code-nav.cn/memecub/public/'+self.right+'.png'
        paths = patch.multiple(media, LEDGER=root/'ledger.sqlite', INVENTORY=root/'inv.sqlite',
                               CATALOG=root/'cat.sqlite', PUBLIC=root/'public', OUTPUT=self.folder, STOP=False)
        paths.start()
        self.addCleanup(paths.stop)
        with closing(sqlite3.connect(media.INVENTORY)) as db:
            db.executescript(inventory.SCHEMA)
            for key in [self.right,self.other]:
                db.execute("INSERT INTO items(source_id,slug,page_url,title,image_url,locale) VALUES(?,?,?,?,?,'zh')",
                           (key,key,'https://memecub.com/zh/meme/'+key,key,
                            'https://gpic.code-nav.cn/memecub/public/'+key+'.png'))
            db.execute("""INSERT INTO category_page_cards(collection_url,position,source_id,detail_url,evidence,observed_at)
                          VALUES(?,85,?,?,?,?)""",(self.page,self.right,'https://memecub.com/zh/meme/'+self.right,'observed','2026-11-26'))
            db.commit()
        self.db = media.open_ledger()
        self.addCleanup(self.db.close)
        media.attach_inventory(self.db)
        item = dict(self.db.execute('SELECT * FROM inv.download_queue WHERE source_id=?',(self.right,)).fetchone())
        media.record(self.db,item,'blocked',code=403)
        media.set_control(self.db,'pause','HTTP 403 at '+self.url+' (recorded); Retry-After=')
        self.db.commit()

    def test_deferred_after_cold_restart_and_later_retry_after(self):
        with patch('time.time',return_value=1000):
            self.db.execute("UPDATE media SET checked=100 WHERE state='blocked'")
            self.db.commit()
            self.assertEqual(media.plan_recovery(self.db),86500)
            with closing(media.open_ledger()) as fresh, patch.object(media,'fetch',side_effect=AssertionError('early request')):
                self.assertEqual(media.check_recovery(fresh)['state'],'wait')
                media.set_control(fresh,'pause','HTTP 429 at '+self.url+' (recorded); Retry-After=172800')
                fresh.commit()
                self.assertEqual(media.plan_recovery(fresh),172900)

    def test_explicit_permission_and_operator_stop_prevent_restart(self):
        media.set_control(self.db,'recovery_enabled','1')
        error=urllib.error.HTTPError(self.url,403,'Forbidden',{'Content-Type':'application/xml'},
                                     io.BytesIO(b'<Error><Code>AccessDenied</Code></Error>'))
        with patch.object(media,'fetch',side_effect=error):
            result=media.check_recovery(self.db)
        self.assertTrue(result['manual_review'])
        self.assertEqual(media.control(self.db,'recovery_enabled'),'0')
        self.assertRaises(ValueError,media.plan_recovery,self.db)
        media.set_control(self.db,'stop_requested','1')
        media.set_control(self.db,'recovery_passed_for',media.control(self.db,'pause'))
        self.assertFalse(media.restart_after_check(self.db))
        self.assertTrue(media.requires_permission(403,{},b'Please complete the CAPTCHA'))
        self.assertTrue(media.requires_permission(401,{},b''))

    def test_valid_original_runs_once_and_resumes_at_single_worker(self):
        png=self.folder/(self.right+'.png')
        Image.new('RGB',(10,11),'green').save(png)
        original=media.decode_asset(png)
        media.set_control(self.db,'recovery_enabled','1')
        now=media.time.time()
        self.db.execute('UPDATE media SET checked=?',(now-100000,))
        self.db.commit()
        def healthy(item,*,health):
            self.assertEqual(item['image_url'],self.url)
            health.update(http_status=200,headers={'Content-Type':'image/png'})
            return dict(original,path='/assets/demo-reference/'+png.name,reused=False,transferred=True)
        def stop_after_work(db,once,delay,workers):
            self.assertEqual((once,delay,workers),(False,3,1))
            media.set_control(db,'status','current')
        with patch.object(media,'fetch',side_effect=healthy) as get, patch.object(media,'work',side_effect=stop_after_work) as batch, redirect_stdout(io.StringIO()):
            media.watch_recovery(self.db)
        self.assertEqual(get.call_count,1)
        self.assertEqual(batch.call_count,1)
        self.assertEqual(media.catalog.find(media.CATALOG,self.right)['asset_sha256'],original['sha'])
        self.assertEqual(media.control(self.db,'recovery_enabled'),'0')
        self.assertEqual(media.control(self.db,'pause'),'')

    def test_decodable_substitute_at_the_same_url_does_not_release_queue(self):
        raw = io.BytesIO()
        Image.new('RGB',(10,8),'blue').save(raw,format='GIF')
        raw.seek(0)
        raw.headers={'Content-Type':'image/gif'}
        @contextmanager
        def replaced(url,*,capture_error,allow_redirect):
            self.assertEqual((url,capture_error,allow_redirect),(self.url,True,False))
            yield raw,False
        media.set_control(self.db,'recovery_enabled','1')
        with patch.object(media,'open_media',replaced):
            proof=media.check_recovery(self.db)
        self.assertEqual(proof['http_status'],200)
        self.assertEqual(proof['state'],'still_paused')
        self.assertTrue(proof['manual_review'])
        self.assertEqual(media.control(self.db,'recovery_enabled'),'0')
        self.assertFalse(list(self.folder.iterdir()))

    def test_ranked_category_continues_without_click_demand(self):
        self.db.execute("DELETE FROM media")
        keys=[r['source_id'] for r in media.candidate_batch(self.db,2)]
        self.assertEqual(keys,[self.right,self.other])
        self.assertEqual(media.candidate_batch(self.db,1)[0]['source_id'],self.right)
