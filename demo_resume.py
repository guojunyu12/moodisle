"""Resume an explicitly enrolled local demonstration if an active worker disappeared."""
import ipaddress
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path
try:
    import fcntl
except ImportError:
    fcntl = None

ROOT = Path(__file__).resolve().parent
MARKER = 'resume-on-open.json'
WORKERS = {'inventory': 'site-inventory.sqlite', 'media_sync': 'media-cache.sqlite'}
FILES = ('site-inventory.sqlite', 'media-cache.sqlite', '../reference-demo.sqlite3')


def identity(folder):
    """A newly created or replaced database is a different job."""
    result = []
    for name in FILES:
        info = (folder / name).stat()
        if not info.st_size:
            raise ValueError('Empty database')
        result.append([info.st_dev, info.st_ino])
    return result


def held(lockfile):
    with lockfile.open('rb') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


def category_checkpoint(folder, state):
    path = folder/'category-capture-state.json'
    try:
        last = json.loads(path.read_text(encoding='utf8'))
        if not isinstance(last,dict) or type(last.get('pid')) is not int or last['pid']<=0:
            return {}
        when = datetime.fromisoformat(last['at']).timestamp()
        if when < datetime.fromisoformat(state['seeded_at']).timestamp():
            return {}
        # An explicitly started general inventory run may have taken over this same lock later.
        if (category_can_resume(last) and state.get('worker_status')=='running' and state.get('running_since')
                and datetime.fromisoformat(state['running_since']).timestamp()>when):
            return {}
        category = last.get('category')
        if category is not None and not re.fullmatch(r'https://memecub\.com/(?:zh/)?c/[a-z0-9-]+',category):
            return {}
        return last
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return {}


def source_blocked(inv, state):
    return (bool(state.get('pause')) or state.get('stop_requested') not in ('','0')
            or bool(inv.execute("SELECT 1 FROM pages WHERE state='blocked' LIMIT 1").fetchone()))


def category_can_resume(last):
    return (last.get('state') in ('starting','running','backoff') and not last.get('service')
            and not re.search(r'401|403|429|captcha|verification required|operator stop|permission denied',
                              str(last.get('reason','')),re.I))


def category_rate_check(folder, last):
    """A single authorized check must match the exact public button and saved pagination checkpoint."""
    service=last.get('service')
    if (last.get('state')!='paused' or not isinstance(service,dict) or service.get('http_status')!=429
            or last.get('reason')!='HTTP 429 on /api/v1/search'
            or service.get('source_path')!='/api/v1/search' or last.get('category')!=service.get('collection_url')):
        return {}
    try:
        check=json.loads((folder/'category-rate-recovery.json').read_text(encoding='utf8'))
        if (not isinstance(check,dict) or check.get('authorized') is not True
                or check.get('mode')!='normal-category-button' or check.get('site')!='https://memecub.com'
                or check.get('state') not in ('waiting','probing')
                or not re.fullmatch(r'https://memecub\.com/(?:zh/)?c/[a-z0-9-]+',check['collection_url'])):
            return {}
        for key in ('collection_url','source_path','seen_at','last_saved_page','last_saved_position'):
            if check[key]!=service[key]:
                return {}
        due=check['due']
        if (type(due) not in (int,float) or not math.isfinite(due)
                or due < datetime.fromisoformat(service['seen_at']).timestamp()+1800
                or any(type(check[key]) is not int or check[key]<0 for key in ('last_saved_page','last_saved_position'))):
            return {}
        if any(last.get(key,service[key])!=service[key] for key in ('last_saved_page','last_saved_position')):
            return {}
        return check
    except (OSError,ValueError,TypeError,KeyError,OverflowError):
        return {}


def workload(folder):
    def database(file):
        return closing(sqlite3.connect((folder/file).resolve().as_uri()+'?mode=ro', uri=True, timeout=.35))

    with database(WORKERS['inventory']) as inv, database(WORKERS['media_sync']) as media, database(FILES[2]) as catalog:
        state = dict(inv.execute('SELECT key,value FROM worker_state'))
        control = dict(media.execute('SELECT key,value FROM control'))
        if not state.get('seeded_at') or state.get('stop_requested') not in ('','0'):
            return {}, None
        if not (inv.execute('SELECT 1 FROM pages LIMIT 1').fetchone() and inv.execute('SELECT 1 FROM items LIMIT 1').fetchone()
                and media.execute('SELECT 1 FROM media LIMIT 1').fetchone() and catalog.execute('SELECT 1 FROM demo_item LIMIT 1').fetchone()):
            return {}, None
        tasks = {}
        category = category_checkpoint(folder,state)
        refused = source_blocked(inv,state)
        if category_can_resume(category) and not refused:
            tasks['category_pages'] = ['--browse']
        elif not refused and category_rate_check(folder,category).get('state')=='waiting':
            tasks['category_pages'] = ['--recover-rate']
        recovering = control.get('recovery_enabled') == '1' and control.get('stop_requested') != '1'
        if (recovering and control.get('recovery_due')
                and control.get('status') != 'stopped' and control.get('pause','').startswith(('HTTP 403 ', 'HTTP 429 '))):
            # The explicitly enabled watcher owns the media lock and checks one original
            # after its saved deadline. It validates the file before clearing the pause.
            tasks['media_sync'] = ['watch-recovery']
            return tasks, state['seeded_at']
        if (recovering and not control.get('pause') and control.get('recovery_slow') == '1'
                and control.get('status') in ('running','downloading','waiting for public inventory')):
            tasks['media_sync'] = ['run']
            return tasks, state['seeded_at']
        if (refused or state.get('worker_status') == 'paused' or control.get('pause')
            or control.get('status') in ('paused','stopped')
            or media.execute("SELECT 1 FROM media WHERE state='blocked' LIMIT 1").fetchone()):
            return tasks, state['seeded_at']
        remaining = int(state.get('run_budget', '0')) - int(state.get('run_requests', '0'))
        pending = bool(inv.execute("SELECT 1 FROM pages WHERE state IN ('queued','retry') LIMIT 1").fetchone())
        if (pending and remaining > 0 and state.get('worker_status') == 'running'
                and category.get('state') not in ('starting','running','backoff','paused','stopped')):
            tasks['inventory'] = ['--crawl', str(remaining)]
        if control.get('status') in ('running','downloading','waiting for public inventory'):
            missing = pending
            if not missing:
                media.execute('ATTACH DATABASE ? AS inv', ((folder/WORKERS['inventory']).resolve().as_uri()+'?mode=ro',))
                missing = media.execute("""SELECT 1 FROM inv.download_queue q LEFT JOIN media m ON m.source_id=q.source_id
                    WHERE m.source_id IS NULL OR m.state NOT IN ('complete','gone','unsupported','blocked') LIMIT 1""").fetchone()
            if missing:
                tasks['media_sync'] = ['run']
        return tasks, state['seeded_at']


def enroll_existing(folder, port, delay):
    """Called once for the authorized, already-running job. Web startup never enrolls jobs."""
    tasks, seeded = workload(folder)
    if set(tasks) != set(WORKERS) or not all(held(folder/(db+'.worker.lock')) for db in WORKERS.values()):
        raise ValueError('Both existing workers must be active to enroll this demonstration')
    value = {'databases':identity(folder),'seeded_at':seeded,'port':port,'inventory_delay':delay}
    with (folder/MARKER).open('x', encoding='utf8') as marker:
        json.dump(value, marker)


def launch_missing(folder, name, args):
    # The child inherits the launch lock. A second server cannot race the interval
    # between Popen and the worker acquiring its own database lock.
    owner = 'inventory' if name=='category_pages' else name
    worker_lock = folder/(WORKERS[owner]+'.worker.lock')
    if held(worker_lock):
        return False
    with (folder/(owner+'.resume.lock')).open('a+b') as launch:
        try:
            fcntl.flock(launch, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        if held(worker_lock):
            return False
        with (folder/(name+'.log')).open('ab') as log:
            worker = subprocess.Popen([sys.executable, '-u', str(folder/(name+'.py')), *args], cwd=folder,
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                env={**os.environ,'CATEGORY_RESUME':'1'} if name=='category_pages' else None,
                start_new_session=True, pass_fds=(launch.fileno(),))
            threading.Thread(target=worker.wait, daemon=True).start()
        return True


def on_open(host, port, data_dir, demo_catalog):
    standard = (ROOT/'data').resolve()
    try:
        local = host=='localhost' or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return []
    if (not fcntl or not local or port <= 0 or not demo_catalog or os.environ.get('MOODISLE_LOCAL_DEMO')=='0'
        or Path(data_dir).resolve()!=standard or Path(demo_catalog).resolve()!=standard/'reference-demo.sqlite3'):
        return []
    folder = standard/'demo-sync'
    try:
        mark = json.loads((folder/MARKER).read_text(encoding='utf8'))
        if mark['port']!=port or mark['databases']!=identity(folder):
            return []
        tasks, seeded = workload(folder)
        if not seeded or seeded!=mark['seeded_at']:
            return []
        started = []
        for worker, args in tasks.items():
            if worker=='inventory':
                args += ['--delay', str(max(1.0,float(mark['inventory_delay'])))]
            if (folder/(worker+'.py')).is_file() and launch_missing(folder,worker,args):
                started.append(worker)
        return started
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return []  # Missing, cleared or inaccessible state must not start another queue.
