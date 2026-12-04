"""Fetch anonymous public website images into the independently indexed local web demo."""
import argparse
import concurrent.futures
import contextlib
import datetime as dt
import errno
import email.utils
import fcntl
import hashlib
import http.client
import io
import json
import os
from pathlib import Path, PurePath
import re
import signal
import ssl
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from PIL import Image, UnidentifiedImageError
try:
    import urllib3
except ImportError:
    urllib3 = None

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
import reference_demo as catalog

PUBLIC = ROOT / "public"
OUTPUT = PUBLIC / "assets" / "demo-reference"
INVENTORY = HERE / "site-inventory.sqlite"
LEDGER = HERE / "media-cache.sqlite"
CATALOG = ROOT / "data" / "reference-demo.sqlite3"
SUFFIX = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif", "AVIF": ".avif"}
STATIC_BY_SHA = {}
CLIENT = threading.local()
STOP = False
TLS = ssl.create_default_context()
# The python.org macOS distribution can lack the system trust store.
if Path("/etc/ssl/cert.pem").is_file():
    TLS.load_verify_locations("/etc/ssl/cert.pem")

SCHEMA = """
CREATE TABLE IF NOT EXISTS media(
 source_id TEXT PRIMARY KEY, slug TEXT, site_url TEXT, image_url TEXT, source_updated TEXT,
 state TEXT NOT NULL, used_path TEXT, asset_sha256 TEXT, reference_sha256 TEXT,
 width INTEGER, height INTEGER, frames INTEGER, format TEXT, file_bytes INTEGER,
 reused INTEGER, attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0,
 error TEXT, http_status INTEGER, dirty INTEGER DEFAULT 0, checked REAL
);
CREATE INDEX IF NOT EXISTS media_work ON media(state,next_try);
CREATE INDEX IF NOT EXISTS media_sha ON media(asset_sha256);
CREATE TABLE IF NOT EXISTS control(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS demand(source_id TEXT PRIMARY KEY, requested_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS demand_recent ON demand(requested_at DESC);
"""


def control(db, key, default=""):
    row = db.execute("SELECT value FROM control WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def set_control(db, key, value):
    db.execute("INSERT OR REPLACE INTO control(key,value) VALUES(?,?)", (key, str(value)))


def open_ledger():
    db = sqlite3.connect(LEDGER.resolve().as_uri(), uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    columns = {r[1] for r in db.execute("PRAGMA table_info(media)")}
    for name, kind in (("unreadable_path","TEXT"),("unreadable_bytes","INTEGER"),("tls_reused","INTEGER"),("download_ms","INTEGER")):
        if name not in columns:
            db.execute("ALTER TABLE media ADD COLUMN " + name + " " + kind)
    if "invalid_sha256" not in columns:
        db.execute("ALTER TABLE media ADD COLUMN invalid_sha256 TEXT")
    if "resolved_url" not in columns:
        db.execute("ALTER TABLE media ADD COLUMN resolved_url TEXT")
    return db


def valid_url(url):
    if not isinstance(url, str):
        return False
    p = urllib.parse.urlsplit(url)
    path = urllib.parse.unquote(p.path)
    return (p.scheme == "https" and not p.fragment and "\\" not in path and ".." not in path.split("/")
            and ((p.netloc == "gpic.code-nav.cn" and path.startswith("/memecub/public/"))
                 or (p.netloc == "memecub.com" and path.startswith(("/assets/", "/images/", "/public/"))))
            and re.search(r"\.(?:png|jpe?g|gif|webp|avif)$", path, re.I) is not None)


class Redirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow=True):
        self.allow = allow

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.allow:
            raise ValueError("The recovery URL redirected")
        if not valid_url(newurl):
            raise ValueError("Redirect did not identify an allowed public image")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@contextlib.contextmanager
def open_media(url, *, capture_error=True, allow_redirect=True):
    """Public GET with the existing trust settings. A redirect never leaves the allowlist."""
    headers = {"User-Agent":"Moodisle-Local-Demo-Media/1.0","Accept":"image/*","Accept-Encoding":"identity"}
    # Preserve the system's existing proxy routing and authentication, if configured.
    if urllib3 is None or any(urllib.request.getproxies().get(k) for k in ("https","all")):
        op=urllib.request.build_opener(Redirect(allow_redirect),urllib.request.HTTPSHandler(context=TLS))
        with op.open(urllib.request.Request(url,headers=headers),timeout=25) as response:
            yield response, None
        return
    if not getattr(CLIENT,"pool",None):
        CLIENT.pool = urllib3.PoolManager(num_pools=2,maxsize=1,block=True,ssl_context=TLS)
        CLIENT.previous_socket = None
    current = url
    try:
        for _ in range(5):
            if not valid_url(current):
                raise ValueError("Unapproved public media redirect")
            response = CLIENT.pool.request("GET",current,headers=headers,timeout=urllib3.Timeout(connect=10,read=25),
                                           preload_content=False,decode_content=False,redirect=False,retries=False)
            conn = response.connection
            socket = getattr(conn,"sock",None)
            reused = socket is not None and socket is CLIENT.previous_socket
            CLIENT.previous_socket = socket
            try:
                if response.status in (301,302,303,307,308):
                    if not allow_redirect:
                        raise ValueError("The recovery URL redirected")
                    location = response.headers.get("Location")
                    if not location:
                        raise ValueError("Missing redirect location")
                    current = urllib.parse.urljoin(current,location)
                    response.close()
                    continue
                if response.status != 200:
                    error_body = io.BytesIO(response.read(4096)) if capture_error else None
                    raise urllib.error.HTTPError(current,response.status,response.reason,response.headers,error_body)
                yield response,reused
                return
            finally:
                if not response.closed:
                    response.close()
                response.release_conn()
        raise ValueError("Too many public image redirects")
    except urllib3.exceptions.HTTPError as exc:
        raise OSError(str(exc)) from exc


def decode_asset(path):
    size = path.stat().st_size
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(block)
    with Image.open(path) as header:
        kind, (width, height) = header.format, header.size
        if kind not in SUFFIX:
            raise ValueError("Unsupported actual image format: " + str(kind))
        header.verify()
    with Image.open(path) as img:
        frames = getattr(img, "n_frames", 1)
        for frame in range(frames):
            img.seek(frame)
            img.load()
    return dict(sha=sha.hexdigest(), size=size, format=kind, width=width, height=height, frames=frames)


class InvalidOriginal(ValueError):
    def __init__(self, path, error, source_id, url):
        with path.open("rb") as raw:
            sha = hashlib.sha256()
            for block in iter(lambda:raw.read(1024*1024),b""):
                sha.update(block)
            self.sha = sha.hexdigest()
        self.size = path.stat().st_size
        suffix = Path(urllib.parse.urlsplit(url).path).suffix.lower()
        directory = LEDGER.parent / "unreadable" / source_id
        directory.mkdir(parents=True,mode=0o700,exist_ok=True)
        archive = directory / (self.sha + (suffix if suffix in {".gif",".png",".jpg",".jpeg",".webp",".avif"} else ".bin"))
        os.chmod(path,0o600)
        os.replace(path,archive)
        self.archive = str(archive.relative_to(LEDGER.parent))
        super().__init__(f"{error}; source sha256={self.sha}")



def usable_local(path):
    try:
        return decode_asset(path)
    except (OSError, EOFError, ValueError, Image.DecompressionBombError, SyntaxError):
        return {}


def by_hash(sha):
    canonical = STATIC_BY_SHA.get(sha)
    if not canonical and CATALOG.is_file():
        uri = CATALOG.resolve().as_uri() + "?mode=ro"
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=15)) as db:
            row = db.execute("SELECT data FROM demo_item JOIN demo_alias USING(n) WHERE alias=?", ("sha:" + sha,)).fetchone()
            canonical = json.loads(row[0]) if row else None
    if not canonical or not canonical.get("src", "").startswith("/assets/"):
        return None
    path = (PUBLIC / canonical["src"].lstrip("/")).resolve()
    if not path.is_relative_to((PUBLIC / "assets").resolve()) or not path.is_file():
        return None
    return canonical if usable_local(path).get("sha") == sha else None


def source_license(url):
    if not url:
        return ""
    parts = urllib.parse.urlsplit(url)
    host, path = parts.netloc.lower(), parts.path.lower().rstrip("/")
    if parts.scheme not in ("http", "https"):
        return ""
    if host in ("creativecommons.org", "www.creativecommons.org"):
        if path.startswith("/publicdomain/zero/1.0"):
            return "CC0 1.0"
        match = re.fullmatch(r"/licenses/(by(?:-[a-z]+)*)/([1-4]\.0)", path)
        if match:
            return "CC " + match[1].upper() + " " + match[2]
    if host in ("opensource.org", "www.opensource.org") and path in ("/license/mit","/licenses/mit"):
        return "MIT"
    if host in ("apache.org","www.apache.org") and path == "/licenses/license-2.0":
        return "Apache-2.0"
    return ""


def fetch(entry, *, health=None):
    source_id, url = entry["source_id"], entry.get("resolved_url") or entry["image_url"]
    if not re.fullmatch("[a-z0-9]{12}", source_id) or not valid_url(url):
        raise ValueError("Unsupported source identifier or public image URL")
    # A preview is not an original. Leave it visible in the ledger for later metadata.
    if any(part in urllib.parse.urlsplit(url).path.split("/") for part in ("thumb", "display")):
        raise ValueError("Only a preview was listed")
    known = entry.get("known")
    if known:
        src = known.get("src") or ""
        path = (PUBLIC / src.lstrip("/")).resolve()
        if (src.startswith("/assets/") and path.is_relative_to((PUBLIC / "assets").resolve()) and path.is_file()
                and known.get("reference_media_url") == url
                and known.get("reference_match") == "identical-bytes"):
            actual = usable_local(path)
            if (actual and actual["sha"] == known.get("reference_sha256")
                    and known.get("asset_sha256") in (None, "", actual["sha"])):
                return dict(actual, path=src, reused=True, known=known, transferred=False)
    name = None
    try:
        started = time.monotonic()
        request = open_media(url) if health is None else open_media(url,capture_error=True,allow_redirect=False)
        with request as (response, tls_reused), tempfile.NamedTemporaryFile(
                dir=OUTPUT, prefix="." + source_id + "-", suffix=".pending", delete=False) as out:
            name = Path(out.name)
            if health is not None:
                health.update(http_status=200,headers=safe_headers(response.headers))
                content_type = response.headers.get("Content-Type","").lower()
                if requires_permission(200,response.headers,b""):
                    health["manual_review"] = True
                    raise ValueError("The source requested authentication or verification")
                if content_type.startswith("text/") or "json" in content_type or "xml" in content_type:
                    error_body = response.read(4096)
                    health["manual_review"] = requires_permission(200,response.headers,error_body)
                    raise ValueError("The recorded URL returned text instead of the original image")
            while True:
                block = response.read(256 * 1024)
                if not block:
                    break
                out.write(block)
            expected = response.headers.get("Content-Length")
            if expected and int(expected) != out.tell():
                raise ConnectionError("Truncated response")
            out.flush()
            os.fsync(out.fileno())
        try:
            actual = decode_asset(name)
        except (OSError, ValueError, EOFError, SyntaxError, Image.DecompressionBombError) as exc:
            raise InvalidOriginal(name, exc, source_id, url) from exc
        if health is not None:
            suffix = PurePath(urllib.parse.urlsplit(url).path).suffix.lower()
            if SUFFIX[actual["format"]] != (".jpg" if suffix==".jpeg" else suffix):
                raise ValueError("The decoded file type differs from the recorded original URL")
        actual["tls_reused"] = tls_reused
        actual["download_ms"] = round(1000*(time.monotonic()-started))
        equivalent = by_hash(actual["sha"])
        if equivalent:
            return dict(actual, path=equivalent["src"], reused=True, known=equivalent, transferred=True)
        destination = OUTPUT / (source_id + SUFFIX[actual["format"]])
        if destination.is_file() and usable_local(destination).get("sha") == actual["sha"]:
            name.unlink()
        else:
            os.chmod(name, 0o644)
            os.replace(name, destination)
        result = dict(actual, path="/" + str(destination.relative_to(PUBLIC)), reused=False, transferred=True)
        if (known and known.get("reference_match") == "identical-pixels"
                and known.get("reference_media_url") == url and known.get("reference_sha256") == actual["sha"]):
            result["known"] = known
        return result
    finally:
        if name is not None:
            name.unlink(missing_ok=True)


def memberships(db, source_id):
    return [dict(r) for r in db.execute(
        "SELECT collection_key,collection_type,position FROM inv.memberships WHERE source_id=?", (source_id,))]


def source_category(value):
    return value if isinstance(value,str) and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*",value) else ""


def media_kind(groups, image_format, frames):
    supported = set(groups)
    if image_format == "GIF" or frames > 1:
        return "gif"
    if "classic-art" in supported:
        return "artwork"
    if "reaction-photos" in supported:
        return "photo"
    if supported & {"smileys-emotion","activities","animals-nature","food-drink","objects","travel-places","people-body","symbols","flags"}:
        return "emoji"
    return "meme"


def as_catalog(entry, decoded, members):
    sid, title = entry["source_id"], entry["title"]
    groups = list(dict.fromkeys(m["collection_key"] for m in members if m["collection_type"] == "category"))
    tags = list(dict.fromkeys(m["collection_key"] for m in members if m["collection_type"] == "tag"))
    pos = {m["collection_key"]: m["position"] for m in members if isinstance(m["position"], int) and m["collection_type"] == "category"}
    breadcrumb = source_category(entry["category"])
    if breadcrumb and breadcrumb not in groups:
        groups.append(breadcrumb)
    kind = media_kind(groups, decoded["format"], decoded["frames"])
    page = entry["page_url"]
    media_url = entry.get("resolved_url") or entry["image_url"]
    source = entry.get("upstream_url") or page
    author = entry.get("author") or ""
    row = dict(id=entry["slug"], reference_id=sid, reference_url=page,
               title=title, title_en=title, alt=title, alt_en=title, scene=entry["description"] or "",
               scene_en=(entry["description"] or "") if entry["locale"] == "en" else "",
               category=entry["category"] or "life", kind=kind, tags=tags, tags_en=[],
               demo_collections=groups, reference_positions=pos, src=decoded["path"],
               width=decoded["width"], height=decoded["height"], frames=decoded["frames"],
               source_url=source, original_asset_url=media_url, author=author,
               license="仅限本机演示", license_url=page, local_demo_only=True, commercial=False,
               commercial_use=False, attribution_required=True, credit=entry["credit"] or (title + (" · " + author if author else "") + " · " + source),
               reference_media_url=media_url, reference_sha256=decoded["sha"],
               asset_sha256=decoded["sha"], reference_match="identical-bytes", reference_evidence="public-detail-original")
    if breadcrumb:
        row["source_category"] = breadcrumb
    if entry["license_url"]:
        row["source_stated_license_url"] = entry["license_url"]
        stated = source_license(entry["license_url"])
        if stated:
            row["source_stated_license"] = stated
            row["license"] = stated + "（原站标注）"
            row["license_url"] = entry["license_url"]
    if entry["commercial"] is not None:
        row["source_stated_commercial"] = bool(entry["commercial"])
    old = decoded.get("known")
    if old:
        # Independent, already verified licensing evidence takes precedence over a local-demo label.
        if not old.get("local_demo_only") and old.get("license"):
            row.update({k: old[k] for k in catalog._MEDIA_FIELDS if k in old})
            row.pop("local_demo_only", None)
            row.update(src=decoded["path"], width=decoded["width"], height=decoded["height"], asset_sha256=decoded["sha"])
        if not decoded.get("transferred"):
            row["reference_match"] = old["reference_match"]
            row["reference_sha256"] = old.get("reference_sha256", decoded["sha"])
        else:
            row["reference_match"] = "identical-bytes"
            row["reference_sha256"] = decoded["sha"]
        row["reference_media_url"] = media_url
        row["tags"] = list(dict.fromkeys(old.get("tags", []) + tags))
        row["tags_en"] = old.get("tags_en", [])
        row["demo_collections"] = list(dict.fromkeys(old.get("demo_collections", []) + groups))
        if not title or entry["metadata_state"] != "detail":
            for k in ("title", "title_en", "alt", "alt_en", "scene", "scene_en", "category", "kind"):
                if old.get(k) and not (k == "kind" and groups and kind != "meme"):
                    row[k] = old[k]
    return row


def backfill_breadcrumbs(db):
    if control(db,"breadcrumb_version") == "1":
        return
    changes = []
    records = db.execute("""SELECT m.source_id,m.format,m.frames,q.category FROM media m
                            JOIN inv.download_queue q USING(source_id)
                            WHERE m.state='complete' AND q.category IS NOT NULL ORDER BY m.source_id""")
    for record in records:
        group = source_category(record["category"])
        if not group:
            continue
        old = catalog.find(CATALOG,record["source_id"])
        if not old:
            continue
        groups = list(old.get("demo_collections") or [])
        if group not in groups:
            groups.append(group)
        changed = dict(old, source_category=group, demo_collections=groups)
        derived = media_kind(groups,record["format"],record["frames"] or 1)
        if derived != "meme":
            changed["kind"] = derived
        if changed != old:
            changes.append(changed)
        if len(changes) >= 200:
            catalog.ingest(CATALOG,changes)
            changes.clear()
    if changes:
        catalog.ingest(CATALOG,changes)
    set_control(db,"breadcrumb_version","1")
    db.commit()


def static_assets():
    rows = json.loads((PUBLIC / "catalog.json").read_text(encoding="utf-8"))
    return {r["reference_id"]: r for r in rows if r.get("reference_id") and r.get("reference_match")}


def prioritize(source_ids):
    """Boost public inventory IDs from a local page. Never enqueue a URL or reset a failure."""
    keys = list(dict.fromkeys(k for k in source_ids if isinstance(k,str) and re.fullmatch("[a-z0-9]{12}",k)))[:120]
    if not keys or not INVENTORY.is_file():
        return 0
    placeholders = ",".join("?" for _ in keys)
    with contextlib.closing(open_ledger()) as db:
        db.execute("ATTACH DATABASE ? AS inv", (INVENTORY.resolve().as_uri() + "?mode=ro",))
        eligible = db.execute("SELECT i.source_id FROM inv.items i LEFT JOIN media m USING(source_id) "
                              "WHERE i.source_id IN ("+placeholders+") AND (m.state IS NULL OR m.state NOT IN "
                              "('complete','blocked','gone','unsupported'))", keys).fetchall()
        stamp = time.time()
        db.executemany("INSERT INTO demand(source_id,requested_at) VALUES(?,?) ON CONFLICT(source_id) DO UPDATE "
                       "SET requested_at=max(requested_at,excluded.requested_at)", ((r[0],stamp) for r in eligible))
        db.commit()
        return len(eligible)


def candidate_batch(db, limit):
    now = time.time()
    base = """ FROM inv.download_queue q LEFT JOIN media m USING(source_id) """
    eligible = """(m.source_id IS NULL OR
      (m.state='retry' AND m.next_try<=?) OR
      (m.state!='blocked' AND (coalesce(m.image_url,'')!=q.image_url OR
         (m.state IN ('complete','unsupported','gone') AND coalesce(m.source_updated,'')!=coalesce(q.updated_at,'')) OR
         (m.state='complete' AND m.dirty=1))))"""
    # Keep an ordinary queue slot even if a large result page requests many boosts.
    cutoff = now - 3600
    priority = list(db.execute("SELECT q.*" + base + "JOIN demand d ON d.source_id=q.source_id WHERE "
                               + eligible + " AND d.requested_at>=? ORDER BY d.requested_at DESC,q.source_id LIMIT ?",
                               (now, cutoff, max(0, limit-1))))
    selected = [r["source_id"] for r in priority]
    exclusions = (" AND q.source_id NOT IN (" + ",".join("?" for _ in selected) + ")") if selected else ""
    # Preserve real category positions from the public pages; unknown positions follow ranked originals.
    observations = """SELECT source_id,collection_url,position FROM inv.memberships
                      WHERE collection_type='category' AND position>0"""
    if db.execute("SELECT 1 FROM inv.sqlite_master WHERE type='table' AND name='category_page_cards'").fetchone():
        observations += """ UNION ALL SELECT source_id,collection_url,position FROM inv.category_page_cards
                            WHERE position>0"""
    category_ranks = """LEFT JOIN (SELECT source_id,
                        coalesce(min(CASE WHEN collection_url LIKE '%/zh/%' THEN position END),
                                 min(position)) AS first_position FROM (""" + observations + """)
                        GROUP BY source_id) c ON c.source_id=q.source_id """
    demand_order = "d.requested_at DESC" if limit==1 else "CASE WHEN d.source_id IS NULL THEN 0 ELSE 1 END"
    normal = db.execute("SELECT q.*" + base + category_ranks +
                        "LEFT JOIN demand d ON d.source_id=q.source_id AND d.requested_at>=? WHERE " + eligible + exclusions +
                        " ORDER BY CASE WHEN c.source_id IS NOT NULL AND m.state IS NOT 'complete' THEN 0 "
                        "WHEN q.category>'' AND m.state IS NOT 'complete' THEN 1 "
                        "WHEN c.source_id IS NOT NULL OR q.category>'' THEN 2 ELSE 3 END,"
                        " c.first_position," + demand_order + ","
                        "CASE WHEN m.state='complete' AND m.dirty=1 THEN 0 ELSE 1 END,q.source_id LIMIT ?",
                        (cutoff, now, *selected, limit-len(selected)))
    return [dict(r) for r in (*priority,*normal)]


def update_memberships(db):
    cursor = int(control(db, "membership_cursor", "0"))
    changed = db.execute("""SELECT member.rowid,member.source_id,p.priority FROM inv.memberships member
                            LEFT JOIN inv.pages p ON p.url=member.collection_url
                            WHERE member.rowid>? ORDER BY member.rowid LIMIT 10000""", (cursor,)).fetchall()
    stamp = time.time()
    if changed:
        db.executemany("UPDATE media SET dirty=1 WHERE source_id=? AND state='complete'",
                       [(r["source_id"],) for r in changed])
        db.executemany("""INSERT INTO demand(source_id,requested_at) SELECT ?,? WHERE NOT EXISTS
                       (SELECT 1 FROM media WHERE source_id=? AND state='complete')
                       ON CONFLICT(source_id) DO UPDATE SET requested_at=max(requested_at,excluded.requested_at)""",
                       ((r["source_id"],stamp,r["source_id"]) for r in changed if r["priority"] is not None and r["priority"]<0))
        set_control(db, "membership_cursor", changed[-1]["rowid"])
    if stamp-float(control(db,"demand_cleanup","0")) >= 60:
        db.execute("DELETE FROM demand WHERE requested_at<? OR source_id IN "
                   "(SELECT source_id FROM media WHERE state IN ('complete','blocked','gone','unsupported'))",(stamp-3600,))
        set_control(db,"demand_cleanup",stamp)
    db.commit()



def record(db, entry, state, *, error="", code=None, data=None, row=None):
    sid = entry["source_id"]
    old = db.execute("SELECT attempts FROM media WHERE source_id=?", (sid,)).fetchone()
    attempts = (old[0] if old else 0) + 1
    next_try = time.time() + min(21600, 60 * 2 ** min(attempts - 1, 9)) if state == "retry" else 0
    db.execute("""INSERT INTO media(source_id,slug,site_url,image_url,source_updated,state,used_path,asset_sha256,
     reference_sha256,width,height,frames,format,file_bytes,reused,attempts,next_try,error,http_status,dirty,checked)
     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?) ON CONFLICT(source_id) DO UPDATE SET
     slug=excluded.slug,site_url=excluded.site_url,image_url=excluded.image_url,source_updated=excluded.source_updated,
     state=excluded.state,used_path=coalesce(excluded.used_path,media.used_path),asset_sha256=coalesce(excluded.asset_sha256,media.asset_sha256),
     reference_sha256=coalesce(excluded.reference_sha256,media.reference_sha256),width=coalesce(excluded.width,media.width),
     height=coalesce(excluded.height,media.height),frames=coalesce(excluded.frames,media.frames),format=coalesce(excluded.format,media.format),
     file_bytes=coalesce(excluded.file_bytes,media.file_bytes),reused=coalesce(excluded.reused,media.reused),attempts=excluded.attempts,
     next_try=excluded.next_try,error=excluded.error,http_status=excluded.http_status,dirty=0,checked=excluded.checked""",
     (sid,entry["slug"],entry["page_url"],entry["image_url"],entry["updated_at"],state,data and data["path"],
      data and data["sha"],row and row["reference_sha256"],data and data["width"],data and data["height"],
      data and data["frames"],data and data["format"],data and data["size"],data and int(data["reused"]),
      attempts,next_try,error,code,time.time()))
    if state in {"complete","blocked","gone","unsupported"}:
        db.execute("DELETE FROM demand WHERE source_id=?", (sid,))
    if state == "complete":
        db.execute("""UPDATE media SET invalid_sha256=NULL,resolved_url=?,tls_reused=coalesce(?,tls_reused),
                      download_ms=coalesce(?,download_ms) WHERE source_id=?""",
                   (entry.get("resolved_url") or entry["image_url"],data.get("tls_reused"),data.get("download_ms"),sid))


def summary(db):
    status = {"pid": control(db, "pid"), "pause": control(db, "pause"), "status": control(db, "status"),
              "last_check": control(db, "heartbeat"),
              "recovery_enabled":control(db,"recovery_enabled")=="1","recovery_state":control(db,"recovery_state"),
              "last_recovery_check":control(db,"last_recovery_check"),"recovery_pid":control(db,"recovery_pid"),
              "next_recovery_at":(dt.datetime.fromtimestamp(float(control(db,"recovery_due") or 0),dt.timezone.utc).isoformat(timespec="seconds")
                                  if control(db,"recovery_enabled")=="1" and control(db,"recovery_due") else None),
              "counts": dict(db.execute("SELECT state,count(*) FROM media GROUP BY state")),
              "pending_demand": db.execute("SELECT count(*) FROM demand WHERE requested_at>=?", (time.time()-3600,)).fetchone()[0],
              "formats": dict(db.execute("SELECT format,count(*) FROM media WHERE state='complete' GROUP BY format")),
              "pooled_requests": db.execute("SELECT count(*) FROM media WHERE tls_reused IS NOT NULL").fetchone()[0],
              "tls_connections_reused": db.execute("SELECT count(*) FROM media WHERE tls_reused=1").fetchone()[0],
              "unreadable_originals_saved": db.execute("SELECT count(*) FROM media WHERE unreadable_path IS NOT NULL").fetchone()[0],
              "source_bytes_verified": db.execute("SELECT coalesce(sum(file_bytes),0) FROM media WHERE state='complete'").fetchone()[0],
              "unique_files": db.execute("SELECT count(DISTINCT used_path) FROM media WHERE state='complete'").fetchone()[0],
              "files_reused": db.execute("SELECT count(*) FROM media WHERE state='complete' AND reused=1").fetchone()[0],
              "recent_errors": [dict(r) for r in db.execute("SELECT source_id,state,http_status,error FROM media WHERE error!='' ORDER BY checked DESC LIMIT 3")]}
    if INVENTORY.is_file():
        with contextlib.closing(sqlite3.connect(INVENTORY.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)) as inv:
            status["indexed_source_ids"] = inv.execute("SELECT count(*) FROM items").fetchone()[0]
            status["sources_with_image_url"] = inv.execute("SELECT count(*) FROM download_queue").fetchone()[0]
    return status


def attach_inventory(db):
    if not INVENTORY.is_file():
        raise RuntimeError("Inventory database is missing")
    if "inv" not in {r[1] for r in db.execute("PRAGMA database_list")}:
        db.execute("ATTACH DATABASE ? AS inv", (INVENTORY.resolve().as_uri() + "?mode=ro",))


def work(db, once, delay, workers=3):
    attach_inventory(db)
    if control(db,"byte_originals_version") != "1":
        db.execute("""UPDATE media SET dirty=1 WHERE state='complete' AND reference_sha256!=asset_sha256""")
        set_control(db,"byte_originals_version","1")
        db.commit()
    if control(db, "unreadable_archive_version") != "1":
        # Previously rejected full responses need exactly one normal acquisition to keep the evidence.
        db.execute("""UPDATE media SET state='retry',next_try=0
                    WHERE state='unsupported' AND invalid_sha256 IS NOT NULL AND unreadable_path IS NULL""")
        set_control(db,"unreadable_archive_version","1")
        db.commit()
    backfill_breadcrumbs(db)
    snapshot = static_assets()
    STATIC_BY_SHA.clear()
    STATIC_BY_SHA.update({r["asset_sha256"]: r for r in snapshot.values()
                          if r.get("asset_sha256") and not r.get("local_demo_only")})
    set_control(db, "pid", os.getpid())
    set_control(db, "status", "running")
    db.commit()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    failing_batches = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as io:
        while not STOP and not control(db, "pause"):
            update_memberships(db)
            batch = candidate_batch(db, workers)
            stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
            set_control(db, "heartbeat", stamp)
            set_control(db, "status", "downloading" if batch else "waiting for public inventory")
            db.commit()
            if not batch:
                pending = db.execute("SELECT 1 FROM inv.pages WHERE state IN ('queued','retry') LIMIT 1").fetchone()
                retries = db.execute("SELECT 1 FROM media WHERE state='retry' LIMIT 1").fetchone()
                if once or (not pending and not retries):
                    break
                time.sleep(7)
                continue
            futures = {}
            for item in batch:
                existing = catalog.find(CATALOG, item["source_id"])
                seed = snapshot.get(item["source_id"])
                item["known"] = existing or seed
                if seed and not seed.get("local_demo_only"):
                    original_already_saved = (existing and existing.get("reference_match") == "identical-bytes"
                                              and existing.get("reference_media_url") == item["image_url"])
                    if seed.get("reference_match") == "identical-bytes" or not original_already_saved:
                        item["known"] = seed
                known = item["known"] or {}
                raw = known.get("reference_media_url") or ""
                segments = urllib.parse.urlsplit(item["image_url"]).path.split("/")
                if (("display" in segments or "thumb" in segments) and known.get("reference_id") == item["source_id"]
                        and valid_url(raw) and PurePath(urllib.parse.urlsplit(raw).path).stem == item["source_id"]
                        and known.get("reference_match") in {"identical-bytes", "identical-pixels"}):
                    item["resolved_url"] = raw
                futures[io.submit(fetch, item)] = item
            finished = []
            transient_failures = 0
            for future in concurrent.futures.as_completed(futures):
                item = futures[future]
                try:
                    data = future.result()
                    row = as_catalog(item, data, memberships(db, item["source_id"]))
                    finished.append((item, data, row))
                except urllib.error.HTTPError as exc:
                    code = exc.code
                    if code in (401, 403, 429):
                        state = "blocked"
                        body = exc.read(4096)
                        if requires_permission(code,exc.headers,body):
                            disable_recovery(db,"permission_required")
                        set_control(db, "pause", f"HTTP {code} at {item['image_url']} ({stamp}); Retry-After={exc.headers.get('Retry-After','')}")
                    elif code in (400, 415, 422):
                        state = "unsupported"
                    elif code in (404, 410):
                        state = "gone"
                    else:
                        state = "retry"
                    if state == "retry":
                        transient_failures += 1
                    record(db,item,state,error=str(exc),code=code)
                    exc.close()
                except InvalidOriginal as exc:
                    previous = db.execute("SELECT invalid_sha256 FROM media WHERE source_id=?", (item["source_id"],)).fetchone()
                    state = "unsupported" if previous and previous[0] == exc.sha else "retry"
                    record(db,item,state,error=str(exc),code=200)
                    db.execute("UPDATE media SET invalid_sha256=?,unreadable_path=?,unreadable_bytes=? WHERE source_id=?",
                               (exc.sha,exc.archive,exc.size,item["source_id"]))
                except (ValueError, UnidentifiedImageError, Image.DecompressionBombError, SyntaxError) as exc:
                    record(db,item,"unsupported",error=str(exc))
                except (OSError, EOFError, http.client.HTTPException) as exc:
                    transient_failures += 1
                    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
                        set_control(db,"pause","Insufficient local disk space")
                    record(db,item,"retry",error=str(exc))
            if finished:
                catalog.ingest(CATALOG,(entry[2] for entry in finished))
                for item,data,row in finished:
                    record(db,item,"complete",data=data,row=row,code=200 if data["transferred"] else None)
            db.commit()
            failing_batches = failing_batches + 1 if transient_failures == len(batch) else 0
            wait = max(delay, min(300, 2 ** min(failing_batches, 8))) if failing_batches else delay
            until = time.monotonic() + wait
            while not STOP and not control(db,"pause") and time.monotonic() < until:
                time.sleep(min(2, max(0, until-time.monotonic())))
    set_control(db,"status","paused" if control(db,"pause") else "stopped" if STOP else "current")
    set_control(db,"pid","")
    db.commit()


def retry_after_deadline(db):
    reason = control(db,"pause")
    if "Retry-After=" not in reason:
        return 0
    raw = reason.rsplit("Retry-After=",1)[1].strip()
    if raw.isdecimal():
        event = db.execute("SELECT max(checked) FROM media WHERE state='blocked'").fetchone()[0]
        return (event or time.time()) + int(raw)
    if raw:
        try:
            return email.utils.parsedate_to_datetime(raw).timestamp()
        except (TypeError,ValueError,OverflowError):
            pass
    return 0


def safe_headers(headers):
    # Request IDs, cookies, authentication fields and proxy routing details are unnecessary here.
    keys = ("Date", "Server", "Content-Type", "Content-Length", "Retry-After", "X-Cos-Error-Code", "X-Error-Code")
    return {key: str(headers[key])[:120] for key in keys if headers.get(key)}


def requires_permission(status, headers, body):
    if status in (401,407) or headers.get("WWW-Authenticate") or headers.get("Proxy-Authenticate"):
        return True
    if headers.get("CF-Mitigated","").lower()=="challenge":
        return True
    message = (body[:4096].decode("utf-8","replace")+" "+str(headers.get("X-Cos-Error-Code",""))).lower()
    terms = ("captcha","challenge-platform","verify you are human","verification required","accessdenied",
             "access denied","authentication required","authorization required","permission required",
             "invalidaccesskey","signaturedoesnotmatch","unauthorized","not authorized","验证码","需要授权","无权访问")
    return any(term in message for term in terms)


def disable_recovery(db, reason):
    set_control(db,"recovery_enabled","0")
    set_control(db,"recovery_state",reason)
    set_control(db,"recovery_due","")


def public_error(body):
    try:
        root = ET.fromstring(body[:4096])
    except ET.ParseError:
        return {}
    result = {}
    for key in ("Code", "Message"):
        value = root.findtext(key)
        if not value:
            continue
        # Origin error payloads may also contain credentials, source IPs or private URLs.
        # Publish the service's short prose and omit messages with identifying data.
        if re.fullmatch(r"[\w .,;:'()/-]{1,160}", value) and not re.search(r"\d\.\d|//|[\da-f]{16}", value, re.I):
            result[key.lower()] = value
    return result


def check_recovery(db):
    pause = control(db,"pause")
    blocked_url = re.match(r"HTTP (?:401|403|429) at (https://[^ ]+) ", pause)
    if not blocked_url or not valid_url(blocked_url[1]):
        raise ValueError("No recorded access pause with a public original URL")
    deadline = max(retry_after_deadline(db),float(control(db,"recovery_due") or 0))
    if deadline > time.time():
        return {"state":"wait","retry_at":dt.datetime.fromtimestamp(deadline,dt.timezone.utc).isoformat()}
    attach_inventory(db)
    row = db.execute("""SELECT q.* FROM media m JOIN inv.download_queue q USING(source_id)
                        WHERE m.state='blocked' AND m.image_url=? AND q.image_url=m.image_url""",
                     (blocked_url[1],)).fetchone()
    if not row:
        raise ValueError("The blocked source URL is no longer present in the public inventory")
    item = dict(row)
    timestamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    evidence = {"time":timestamp,"url":item["image_url"],"source_id":item["source_id"],"method":"GET"}
    # Persist the reservation before the network call so a process crash cannot repeat it on restart.
    set_control(db,"recovery_due",time.time()+86400)
    set_control(db,"last_recovery_check",timestamp)
    db.commit()
    try:
        result = fetch(item,health=evidence)
        published = as_catalog(item,result,memberships(db,item["source_id"]))
        catalog.ingest(CATALOG,[published])
        record(db,item,"complete",data=result,row=published,code=200)
        evidence.update(state="verified",sha256=result["sha"],bytes=result["size"],format=result["format"],
                        width=result["width"],height=result["height"],frames=result["frames"])
        set_control(db,"recovery_passed_for",pause)
    except urllib.error.HTTPError as error:
        safe = safe_headers(error.headers)
        with contextlib.closing(error):
            body = error.read(4096)
            details = public_error(body)
        if requires_permission(error.code,error.headers,body) or (400 <= error.code < 500 and error.code not in (403,429)):
            evidence["manual_review"] = True
        evidence.update(state="still_paused",http_status=error.code,reason=error.reason,headers=safe,origin=details)
        record(db,item,"blocked",error=str(error),code=error.code)
        if error.code in (401,403,429):
            set_control(db,"pause",f"HTTP {error.code} at {item['image_url']} ({timestamp}); Retry-After={safe.get('Retry-After','')}")
        set_control(db,"recovery_passed_for","")
    except (OSError,EOFError,ValueError,http.client.HTTPException) as error:
        evidence.update(state="still_paused",error=str(error)[:250])
        set_control(db,"recovery_passed_for","")
        if isinstance(error,InvalidOriginal):
            db.execute("UPDATE media SET invalid_sha256=?,unreadable_path=?,unreadable_bytes=? WHERE source_id=?",
                       (error.sha,error.archive,error.size,item["source_id"]))
        if isinstance(error,ValueError):
            evidence["manual_review"] = True
    if evidence.get("manual_review"):
        disable_recovery(db,"permission_or_source_review")
    db.execute("CREATE TABLE IF NOT EXISTS recovery_checks(checked TEXT PRIMARY KEY, result TEXT NOT NULL)")
    db.execute("INSERT INTO recovery_checks VALUES(?,?)",(timestamp,json.dumps(evidence,ensure_ascii=False)))
    set_control(db,"last_recovery_check",timestamp)
    db.commit()
    return evidence


def plan_recovery(db):
    pause = control(db,"pause")
    if not pause.startswith(("HTTP 403 ","HTTP 429 ")) or control(db,"stop_requested")=="1":
        raise ValueError("There is no eligible access pause to monitor")
    if control(db,"recovery_state") in ("permission_required","permission_or_source_review"):
        raise ValueError("This source requires manual permission or review")
    recent = db.execute("SELECT max(checked) FROM media WHERE state='blocked'").fetchone()[0]
    if not recent:
        raise ValueError("The blocked original is missing from the checkpoint")
    last = control(db,"last_recovery_check")
    if last:
        recent = max(recent,dt.datetime.fromisoformat(last).timestamp())
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recovery_comparisons'").fetchone():
        comparison = db.execute("SELECT max(checked) FROM recovery_comparisons").fetchone()[0]
        if comparison:
            recent = max(recent,dt.datetime.fromisoformat(comparison).timestamp())
    due = max(float(control(db,"recovery_due") or 0), recent+86400, retry_after_deadline(db))
    set_control(db,"recovery_enabled","1")
    set_control(db,"recovery_state","waiting")
    set_control(db,"recovery_due",due)
    db.commit()
    return due


def restart_after_check(db):
    pause = control(db,"pause")
    if not pause or control(db,"recovery_passed_for")!=pause or control(db,"stop_requested")=="1":
        return False
    set_control(db,"pause","")
    set_control(db,"recovery_passed_for","")
    set_control(db,"recovery_due","")
    set_control(db,"recovery_slow","1")
    set_control(db,"recovery_state","downloading")
    set_control(db,"status","running")
    db.execute("UPDATE media SET state='retry',next_try=0 WHERE state='blocked'")
    db.commit()
    return True


def watch_recovery(db):
    if control(db,"recovery_enabled")!="1":
        return
    set_control(db,"recovery_pid",os.getpid())
    db.commit()
    try:
        while not STOP and control(db,"recovery_enabled")=="1" and control(db,"stop_requested")!="1":
            if restart_after_check(db):
                work(db,False,3,1)
                if not control(db,"pause"):
                    if control(db,"status")=="current":
                        disable_recovery(db,"complete")
                        db.commit()
                    break
                continue
            if not control(db,"pause").startswith(("HTTP 403 ","HTTP 429 ")):
                break
            remaining = plan_recovery(db)-time.time()
            if remaining>0:
                while remaining>0 and not STOP and control(db,"recovery_enabled")=="1" and control(db,"stop_requested")!="1":
                    time.sleep(min(15,remaining))
                    remaining=float(control(db,"recovery_due") or 0)-time.time()
                continue
            set_control(db,"recovery_state","checking")
            db.commit()
            print(json.dumps(check_recovery(db),ensure_ascii=False),flush=True)
    finally:
        set_control(db,"recovery_pid","")
        db.commit()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=("run","status","stop","check-recovery","enable-recovery","watch-recovery","resume"))
    parser.add_argument("--once",action="store_true",help="Process only the currently available images")
    parser.add_argument("--delay",type=float,help="Seconds between batches")
    parser.add_argument("--workers",type=int,choices=(1,2,3),help="Maximum concurrent original requests")
    args=parser.parse_args()
    with contextlib.closing(open_ledger()) as db:
        if args.command=="status":
            print(json.dumps(summary(db),ensure_ascii=False));return
        if args.command=="stop":
            set_control(db,"stop_requested","1")
            disable_recovery(db,"operator_stopped")
            if not control(db,"pause"):
                set_control(db,"pause","Operator requested a stop")
            db.commit()
            return
        with open(str(LEDGER)+".worker.lock","a") as guard:
            fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if args.command=="enable-recovery":
                print(dt.datetime.fromtimestamp(plan_recovery(db),dt.timezone.utc).isoformat(timespec="seconds"))
                return
            if args.command=="watch-recovery":
                watch_recovery(db)
                return
            if args.command=="check-recovery":
                print(json.dumps(check_recovery(db),ensure_ascii=False))
                return
            recovering = False
            if args.command=="resume":
                deadline = retry_after_deadline(db)
                if deadline > time.time():
                    next_time = dt.datetime.fromtimestamp(deadline,dt.timezone.utc).isoformat(timespec="seconds")
                    print("The origin requested a pause until " + next_time)
                    return
                pause = control(db,"pause")
                recovering = pause.startswith(("HTTP 401 ","HTTP 403 ","HTTP 429 "))
                if recovering and control(db,"recovery_passed_for")!=pause:
                    print("Run check-recovery once against the recorded URL before resuming.")
                    return
                set_control(db,"pause","")
                set_control(db,"stop_requested","")
                if recovering:
                    set_control(db,"recovery_slow","1")
                db.execute("UPDATE media SET state='retry',next_try=0 WHERE state='blocked'");db.commit()
            if control(db,"pause"):
                print(control(db,"pause"));return
            try:
                slow = recovering or control(db,"recovery_slow")=="1"
                delay = max(args.delay or 0, 3 if slow else 0.5)
                workers = 1 if slow else (args.workers or 3)
                work(db,args.once,delay,workers)
                if control(db,"pause") and control(db,"recovery_enabled")=="1" and not args.once:
                    watch_recovery(db)
            except BaseException as exc:
                db.rollback()
                set_control(db, "status", "interrupted: " + str(exc))
                set_control(db, "pid", "")
                db.commit()
                raise
            print(json.dumps(summary(db),ensure_ascii=False))


def stop_signal(*_):
    global STOP
    STOP=True


if __name__=="__main__":
    for sig in (signal.SIGINT,signal.SIGTERM):
        signal.signal(sig,stop_signal)
    main()
