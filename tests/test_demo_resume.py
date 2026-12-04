import json
import importlib.util
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import demo_resume as resume


def capture_module():
    scripts=Path(__file__).resolve().parents[1]/'data'/'demo-sync'
    spec=importlib.util.spec_from_file_location('category_pages_for_test',scripts/'category_pages.py')
    capture=importlib.util.module_from_spec(spec)
    with patch.object(sys,'path',[str(scripts),*sys.path]):
        spec.loader.exec_module(capture)
    return capture


@unittest.skipUnless(resume.fcntl, 'The demo workers require flock')
class LocalResumeTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(resume, 'ROOT', root))
        self.data = root/'data'
        self.queue = self.data/'demo-sync'
        self.queue.mkdir(parents=True)
        self.catalog = self.data/'reference-demo.sqlite3'
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.executescript('CREATE TABLE demo_item(n); INSERT INTO demo_item VALUES(1);')
        self.inv = self.queue/'site-inventory.sqlite'
        with closing(sqlite3.connect(self.inv)) as db, db:
            db.executescript('''CREATE TABLE worker_state(key PRIMARY KEY,value);
                CREATE TABLE pages(state); INSERT INTO pages VALUES('queued');
                CREATE TABLE items(source_id); INSERT INTO items VALUES('one');
                CREATE VIEW download_queue AS SELECT * FROM items;''')
            db.executemany('INSERT INTO worker_state VALUES(?,?)',
                [('worker_status','running'),('stop_requested','0'),('seeded_at','2026-11-25T17:48:41+00:00'),
                 ('run_budget','100'),('run_requests','21')])
        self.media = self.queue/'media-cache.sqlite'
        with closing(sqlite3.connect(self.media)) as db, db:
            db.executescript('''CREATE TABLE control(key PRIMARY KEY,value); INSERT INTO control VALUES('status','downloading');
                CREATE TABLE media(source_id,state); INSERT INTO media VALUES('one','complete');''')
        for name, file in resume.WORKERS.items():
            (self.queue/(file+'.worker.lock')).touch()
            (self.queue/(name+'.py')).write_text('''import pathlib,sys,time,json
name=pathlib.Path(__file__).stem
with open(name+'.starts','a') as log:print(json.dumps(sys.argv[1:]),file=log)
time.sleep(.15)
pathlib.Path(name+'.finished').touch()
''')
        (self.queue/'category_pages.py').write_text((self.queue/'inventory.py').read_text())

    def open(self, host='127.0.0.1', port=4173):
        return resume.on_open(host,port,self.data,self.catalog)

    def enroll(self):
        with ExitStack() as held:
            for db in resume.WORKERS.values():
                lock=held.enter_context((self.queue/(db+'.worker.lock')).open('a'))
                resume.fcntl.flock(lock,resume.fcntl.LOCK_EX)
            resume.enroll_existing(self.queue,4173,1.25)
            self.assertEqual(self.open(), [])

    def test_enrollment_live_locks_and_race(self):
        self.assertEqual(self.open(), [])
        with self.assertRaises(ValueError):
            resume.enroll_existing(self.queue,4173,1.25)
        self.enroll()
        with (self.queue/'media-cache.sqlite.worker.lock').open('a') as running:
            resume.fcntl.flock(running,resume.fcntl.LOCK_EX)
            self.assertEqual(self.open(), ['inventory'])
            self.assertEqual(self.open(), [])
        self.assertEqual(self.open(), ['media_sync'])
        self.assertEqual(self.open(), [])
        for name in resume.WORKERS:
            for _ in range(100):
                if (self.queue/(name+'.finished')).exists():break
                time.sleep(.02)
            self.assertTrue((self.queue/(name+'.finished')).exists())
        self.assertEqual((self.queue/'inventory.starts').read_text().splitlines(),[json.dumps(['--crawl','79','--delay','1.25'])])
        self.assertEqual((self.queue/'media_sync.starts').read_text().splitlines(),[json.dumps(['run'])])

    def test_alternate_site_and_other_data_do_not_launch(self):
        self.enroll()
        with patch.object(resume, 'launch_missing') as launch:
            self.assertEqual(self.open('0.0.0.0'), [])
            self.assertEqual(self.open(port=0), [])
            self.assertEqual(self.open(port=4100), [])
            self.assertEqual(resume.on_open('localhost',4173,self.queue,self.catalog), [])
            self.assertEqual(resume.on_open('localhost',4173,self.data,None), [])
            with patch.dict(os.environ, {'MOODISLE_LOCAL_DEMO':'0'}):self.assertEqual(self.open(), [])
            self.catalog.rename(self.catalog.with_suffix('.old'))
            with closing(sqlite3.connect(self.catalog)) as db, db:db.execute('CREATE TABLE demo_item(n)')
            self.assertEqual(self.open(), [])
            launch.assert_not_called()

    def test_enrolled_media_recovery_reopens_only_the_waiting_check(self):
        self.enroll()
        with closing(sqlite3.connect(self.media)) as db, db:
            db.executemany("INSERT OR REPLACE INTO control VALUES(?,?)", [
                ('status','paused'),('pause','HTTP 403 at https://example.invalid/a.jpg'),
                ('recovery_enabled','1'),('recovery_due','1999999999')])
        with patch.object(resume,'launch_missing',return_value=True) as launch:
            self.assertEqual(self.open(), ['media_sync'])
            launch.assert_called_once_with(self.queue.resolve(),'media_sync',['watch-recovery'])
            with closing(sqlite3.connect(self.inv)) as db, db:
                db.execute("UPDATE worker_state SET value='paused' WHERE key='worker_status'")
            with closing(sqlite3.connect(self.media)) as db, db:
                db.executemany("INSERT OR REPLACE INTO control VALUES(?,?)", [
                    ('pause',''),('status','downloading'),('recovery_slow','1')])
            launch.reset_mock()
            self.assertEqual(self.open(), ['media_sync'])
            launch.assert_called_once_with(self.queue.resolve(),'media_sync',['run'])
            with closing(sqlite3.connect(self.media)) as db, db:
                db.execute("UPDATE control SET value='Operator requested a stop' WHERE key='pause'")
            launch.reset_mock()
            self.assertEqual(self.open(), [])
            launch.assert_not_called()

    def test_pause_refusal_completed_and_cleared_queue(self):
        self.enroll()
        cases=[(self.inv,"UPDATE worker_state SET value='paused' WHERE key='worker_status'"),
               (self.media,"INSERT INTO control VALUES('pause','HTTP 429')"),
               (self.inv,"INSERT INTO pages VALUES('blocked')"),
               (self.inv,"UPDATE pages SET state='done'"),
               (self.inv,'DELETE FROM items'), (self.media,'DELETE FROM media')]
        with patch.object(resume,'launch_missing') as launch:
            for path,sql in cases:
                with self.subTest(sql=sql):
                    with closing(sqlite3.connect(path)) as db, db:
                        old='\n'.join(db.iterdump()); db.execute(sql)
                    self.assertEqual(self.open(), [])
                    with closing(sqlite3.connect(path)) as db, db:
                        if path==self.inv:db.executescript('DROP VIEW download_queue;DROP TABLE worker_state;DROP TABLE pages;DROP TABLE items;')
                        else:db.executescript('DROP TABLE control;DROP TABLE media;')
                        db.executescript(old)
            launch.assert_not_called()

    def save_category(self, state, **extra):
        evidence={'state':state,'pid':321,'at':'2026-11-27T01:00:00Z',
                  'category':'https://memecub.com/zh/c/objects',**extra}
        (self.queue/'category-capture-state.json').write_text(json.dumps(evidence))

    def test_category_and_cdn_watcher_can_reopen_independently(self):
        self.enroll()
        with closing(sqlite3.connect(self.inv)) as inv, inv:
            inv.execute("UPDATE worker_state SET value='paused' WHERE key='worker_status'")
        with closing(sqlite3.connect(self.media)) as media, media:
            media.executemany("INSERT OR REPLACE INTO control VALUES(?,?)",[
                ('status','paused'),('pause','HTTP 403 at https://example.invalid/p.jpg'),
                ('recovery_enabled','1'),('recovery_due','1999999999')])
        with patch.object(resume,'launch_missing',return_value=True) as launch:
            for status in ('starting','running','backoff'):
                self.save_category(status)
                self.assertEqual(self.open(), ['category_pages','media_sync'])
                self.assertEqual(launch.call_args_list[-2].args[-1],['--browse'])
                self.assertEqual(launch.call_args_list[-1].args[-1],['watch-recovery'])
            for status,extra in [('paused',{}),('complete',{}),('stopped',{}),
                                 ('running',{'service':{'http_status':429}}),
                                 ('backoff',{'reason':'Verification required'}),
                                 ('running',{'at':'2020-01-01T00:00:00Z'}),('running',{'pid':0})]:
                self.save_category(status,**extra)
                self.assertEqual(self.open(),['media_sync'])
            self.save_category('running')
            with closing(sqlite3.connect(self.inv)) as inv, inv:
                inv.execute("INSERT INTO pages VALUES('blocked')")
            self.assertEqual(self.open(),['media_sync'])
            with closing(sqlite3.connect(self.inv)) as inv, inv:
                inv.execute("DELETE FROM pages WHERE state='blocked'")
                inv.execute("INSERT INTO worker_state VALUES('pause','HTTP 403 on public page')")
            self.assertEqual(self.open(),['media_sync'])
            with closing(sqlite3.connect(self.inv)) as inv, inv:
                inv.execute("UPDATE worker_state SET value='1' WHERE key='stop_requested'")
            self.assertEqual(self.open(),[])

    def test_category_race_uses_inventory_ownership_and_must_be_enrolled(self):
        self.save_category('running')
        self.assertEqual(self.open(),[])
        (self.queue/'category-capture-state.json').unlink()
        self.enroll()
        self.save_category('running')
        with closing(sqlite3.connect(self.media)) as media, media:
            media.execute("INSERT INTO control VALUES('pause','Operator stop')")
        self.assertEqual(self.open(port=4100),[])
        for file in ('site-inventory.sqlite.worker.lock','inventory.resume.lock'):
            with (self.queue/file).open('a') as lock:
                resume.fcntl.flock(lock,resume.fcntl.LOCK_EX)
                self.assertEqual(self.open(),[])
        self.assertEqual(self.open(),['category_pages'])
        self.assertEqual(self.open(),[])
        for _ in range(100):
            if (self.queue/'category_pages.finished').exists(): break
            time.sleep(.02)
        self.assertEqual((self.queue/'category_pages.starts').read_text().splitlines(),[json.dumps(['--browse'])])
        self.assertFalse((self.queue/'inventory.starts').exists())

    def test_later_explicit_inventory_run_supersedes_an_old_running_category(self):
        self.enroll()
        self.save_category('running')
        with closing(sqlite3.connect(self.inv)) as inv, inv:
            inv.execute("INSERT INTO worker_state VALUES('running_since','2026-11-27T02:00:00Z')")
        with patch.object(resume,'launch_missing',return_value=True):
            self.assertEqual(self.open(),['inventory','media_sync'])
            self.save_category('paused',reason='HTTP 403')
            self.assertEqual(self.open(),['media_sync'])

    def test_locked_child_checks_for_source_stop_again_during_pagination_backoff(self):
        capture=capture_module()
        self.save_category('backoff',at=datetime.now(timezone.utc).isoformat())
        with closing(sqlite3.connect(self.inv)) as inv, patch.object(capture,'HERE',self.queue):
            def stop(delay):
                self.assertGreater(delay,0)
                with inv:
                    inv.execute("UPDATE worker_state SET value='1' WHERE key='stop_requested'")
            with patch.object(capture.time,'sleep',side_effect=stop) as wait, patch.object(sys,'path',list(sys.path)):
                with self.assertRaisesRegex(SystemExit,'no longer eligible'):
                    capture.confirm_saved_run(inv)
                wait.assert_called_once()

    def arrange_rate_check(self):
        self.enroll()
        service={'http_status':429,'collection_url':'https://memecub.com/zh/c/objects','source_path':'/api/v1/search',
                 'seen_at':'2026-11-27T01:00:00Z','last_saved_page':107,'last_saved_position':3864,
                 'retry_after_present':False,'retry_after':None}
        self.save_category('paused',reason='HTTP 429 on /api/v1/search',service=service)
        check={'site':'https://memecub.com','mode':'normal-category-button','authorized':True,'state':'waiting',
               'due':datetime.fromisoformat(service['seen_at']).timestamp()+1800,
               **{k:service[k] for k in ('collection_url','source_path','seen_at','last_saved_page','last_saved_position')}}
        path=self.queue/'category-rate-recovery.json'
        path.write_text(json.dumps(check))
        with closing(sqlite3.connect(self.media)) as media, media:
            media.executemany("INSERT OR REPLACE INTO control VALUES(?,?)",[
                ('status','paused'),('pause','HTTP 403 at https://example.invalid/p.jpg'),
                ('recovery_enabled','1'),('recovery_due','1999999999')])
        return service,check,path

    def test_matching_enrolled_rate_check_reopens_once_and_preserves_both_waits(self):
        service,check,path=self.arrange_rate_check()
        with patch.object(resume,'launch_missing',return_value=True) as launch:
            self.assertEqual(self.open(),['category_pages','media_sync'])
            self.assertEqual([c.args[-1] for c in launch.call_args_list],[['--recover-rate'],['watch-recovery']])
            for change in [{'authorized':False},{'state':'probing'},{'state':'cancelled'},{'state':'denied'},
                           {'seen_at':'2026-11-27T00:59:58Z'},{'last_saved_position':3863},{'source_path':'/other'},
                           {'site':'https://example.invalid'},{'due':10},{'collection_url':'https://memecub.com/zh/c/activities'}]:
                path.write_text(json.dumps({**check,**change}))
                self.assertEqual(self.open(),['media_sync'])
            path.write_text(json.dumps(check))
            self.save_category('paused',reason='Operator stop',service=service)
            self.assertEqual(self.open(),['media_sync'])
            self.save_category('paused',reason='HTTP 429 on /api/v1/search',service=service)
            with closing(sqlite3.connect(self.inv)) as inv, inv:
                inv.execute("INSERT INTO worker_state VALUES('pause','HTTP 403 on robots.txt')")
            self.assertEqual(self.open(),['media_sync'])
        with closing(sqlite3.connect(self.inv)) as inv,inv:
            inv.execute("DELETE FROM worker_state WHERE key='pause'")
        with (self.queue/'site-inventory.sqlite.worker.lock').open('a') as source, (self.queue/'media-cache.sqlite.worker.lock').open('a') as cdn:
            resume.fcntl.flock(source,resume.fcntl.LOCK_EX)
            resume.fcntl.flock(cdn,resume.fcntl.LOCK_EX)
            self.assertEqual(self.open(),[])

    def test_web_progress_separates_category_and_image_checks(self):
        import server
        service,check,path=self.arrange_rate_check()
        with closing(sqlite3.connect(self.inv)) as inv, inv:
            inv.execute("ALTER TABLE items ADD COLUMN image_url TEXT")
            inv.execute("UPDATE worker_state SET value='paused' WHERE key='worker_status'")
        with closing(sqlite3.connect(self.media)) as db, db:
            db.execute("ALTER TABLE media ADD COLUMN asset_sha256 TEXT")
            db.execute("ALTER TABLE media ADD COLUMN reference_sha256 TEXT")
        with patch.object(server.studio,'demo_path',return_value=self.catalog):
            first=server.Web.demo_progress(None)
            self.assertEqual((first['category_http_status'],first['media_http_status']),(429,403))
            self.assertEqual((first['category_check_at'],first['media_check_at']),(check['due'],'1999999999'))
            path.write_text(json.dumps({**check,'state':'probing'}))
            probing=server.Web.demo_progress(None)
            self.assertIsNone(probing['category_check_at'])
            self.assertEqual(probing['category_check_state'],'probing')
            self.assertEqual(probing['media_check_at'],'1999999999')
            self.save_category('paused',reason='HTTP 403 on /api/v1/search',service={**service,'http_status':403})
            blocked=server.Web.demo_progress(None)
            self.assertEqual((blocked['category_http_status'],blocked['category_check_state'],blocked['media_check_at']),
                             (403,None,'1999999999'))

    @unittest.skipUnless(shutil.which('node'),'The category browser uses installed Node.js')
    def test_browser_can_resolve_installed_playwright_without_external_node_path(self):
        capture=capture_module()
        install=self.queue/'npm-cache'/'_npx'/'arbitrary-key'/'node_modules'/'playwright'
        install.mkdir(parents=True)
        (install/'package.json').write_text('{"name":"playwright","main":"index.js"}')
        (install/'index.js').write_text('exports.chromium = true')
        with patch.dict(os.environ,{'NODE_PATH':'','npm_config_cache':str(self.queue/'npm-cache')}):
            node,env=capture.browser_runtime()
        result=subprocess.run([node,'--print',"require.resolve('playwright')"],cwd=self.queue,env=env,
                              capture_output=True,text=True,check=True)
        self.assertEqual(Path(result.stdout.strip()).resolve(),(install/'index.js').resolve())
