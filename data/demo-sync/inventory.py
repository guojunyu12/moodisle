"""Index public MemeCub website metadata for the local demo. This worker never fetches images."""

import argparse
import contextlib
import datetime as dt
import email.utils
import fcntl
import gzip
import json
import mimetypes
import os
import re
import signal
import sqlite3
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = "https://memecub.com"
AGENT = "Moodisle-Local-Demo-Inventory/1.0"
DETAIL = re.compile(r"^/(?:zh/)?meme/([a-z0-9]{12})(?:-[^/?#]+)?$")
SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
 source_id TEXT PRIMARY KEY, slug TEXT NOT NULL, page_url TEXT NOT NULL,
 zh_url TEXT, en_url TEXT, listed INTEGER DEFAULT 0, lastmod TEXT,
 title TEXT, image_url TEXT, thumbnail_url TEXT, category TEXT,
 author TEXT, license_url TEXT, credit TEXT, description TEXT,
 width INTEGER, height INTEGER, media_type TEXT, suffix TEXT, upstream_url TEXT,
 commercial INTEGER, locale TEXT, metadata_state TEXT NOT NULL DEFAULT 'listed', updated_at TEXT
);
CREATE TABLE IF NOT EXISTS memberships (
 source_id TEXT NOT NULL, collection_url TEXT NOT NULL, collection_type TEXT NOT NULL,
 collection_key TEXT NOT NULL, position INTEGER, PRIMARY KEY(source_id,collection_url)
);
CREATE INDEX IF NOT EXISTS membership_page_position ON memberships(collection_url,position,source_id);
CREATE TABLE IF NOT EXISTS category_page_captures (
 collection_url TEXT NOT NULL,start_position INTEGER NOT NULL,end_position INTEGER NOT NULL,
 page_number INTEGER NOT NULL,has_more INTEGER NOT NULL,terminal INTEGER NOT NULL,
 observed_at TEXT NOT NULL,heading TEXT,manifest TEXT NOT NULL,
 PRIMARY KEY(collection_url,start_position)
);
CREATE TABLE IF NOT EXISTS category_page_cards (
 collection_url TEXT NOT NULL,position INTEGER NOT NULL,source_id TEXT NOT NULL,title TEXT,
 thumbnail_url TEXT,original_url TEXT,width INTEGER,height INTEGER,detail_url TEXT NOT NULL,
 evidence TEXT NOT NULL,observed_at TEXT NOT NULL,
 PRIMARY KEY(collection_url,position)
);
CREATE INDEX IF NOT EXISTS category_card_source ON category_page_cards(source_id);
CREATE TABLE IF NOT EXISTS category_page_evidence (
 collection_url TEXT NOT NULL,start_position INTEGER NOT NULL,source_total INTEGER,
 button_visible INTEGER NOT NULL,basis TEXT NOT NULL,receipts TEXT NOT NULL,
 PRIMARY KEY(collection_url,start_position)
);
CREATE TRIGGER IF NOT EXISTS membership_position_changed
AFTER UPDATE OF position,collection_type,collection_key ON memberships
WHEN OLD.position IS NOT NEW.position OR OLD.collection_type IS NOT NEW.collection_type
 OR OLD.collection_key IS NOT NEW.collection_key
BEGIN
 UPDATE memberships SET rowid=(SELECT max(rowid)+1 FROM memberships)
 WHERE source_id=NEW.source_id AND collection_url=NEW.collection_url;
END;
CREATE TABLE IF NOT EXISTS guide_index (
 guide_url TEXT PRIMARY KEY, locale TEXT NOT NULL, title TEXT NOT NULL,
 section TEXT, position INTEGER NOT NULL, index_url TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS guides (
 url TEXT PRIMARY KEY, slug TEXT NOT NULL, locale TEXT NOT NULL,
 title TEXT NOT NULL, displayed_images INTEGER NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS guide_images (
 guide_url TEXT NOT NULL, position INTEGER NOT NULL, source_id TEXT NOT NULL,
 detail_url TEXT NOT NULL, title TEXT, thumbnail_url TEXT, PRIMARY KEY(guide_url,position)
);
CREATE TABLE IF NOT EXISTS pages (
 url TEXT PRIMARY KEY, kind TEXT NOT NULL, source_id TEXT, priority INTEGER NOT NULL,
 state TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
 next_try REAL NOT NULL DEFAULT 0, http_status INTEGER, error TEXT, checked_at TEXT
);
CREATE INDEX IF NOT EXISTS page_schedule ON pages(state,priority,next_try);
CREATE TABLE IF NOT EXISTS listing_alternates (zh_page TEXT PRIMARY KEY,en_page TEXT NOT NULL UNIQUE);
CREATE INDEX IF NOT EXISTS page_source ON pages(source_id);
CREATE INDEX IF NOT EXISTS page_ready ON pages(priority) WHERE state IN ('queued','retry');
CREATE INDEX IF NOT EXISTS item_group ON items(category);
CREATE INDEX IF NOT EXISTS item_media ON items(metadata_state,image_url);
CREATE TABLE IF NOT EXISTS worker_state (key TEXT PRIMARY KEY,value TEXT);
CREATE VIEW IF NOT EXISTS download_queue AS
 SELECT source_id,slug,page_url,image_url,title,category,author,license_url,credit,
 metadata_state,suffix,width,height,media_type,upstream_url,commercial,locale,description,
 updated_at FROM items WHERE image_url IS NOT NULL AND title IS NOT NULL;
"""


def now():
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def site(url):
    p = urllib.parse.urlsplit(url)
    return (
        p.scheme == "https"
        and p.netloc == "memecub.com"
        and not p.query
        and not p.fragment
    )


def source_id(url):
    match = DETAIL.fullmatch(urllib.parse.urlsplit(url).path)
    return match.group(1) if site(url) and match else None


def segment(url):
    return urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])


def locale(url):
    return "zh" if urllib.parse.urlsplit(url).path.startswith("/zh/") else "en"


def image_url(url):
    if not isinstance(url, str):
        return None
    p = urllib.parse.urlsplit(url)
    if (
        p.scheme != "https"
        or p.netloc != "gpic.code-nav.cn"
        or not p.path.startswith("/memecub/public/")
    ):
        return None
    return url


def original_url(url, key):
    """Only accept an original filename actually published by the source, never a thumbnail or guessed path."""
    url = image_url(url)
    if not url:
        return None
    path = urllib.parse.urlsplit(url).path
    return (
        url
        if re.fullmatch(
            r"/memecub/public/" + re.escape(key) + r"\.(?:jpe?g|png|webp|gif|avif|svg)",
            path,
            re.IGNORECASE,
        )
        else None
    )


def add_page(db, url, kind, priority, key=None):
    db.execute(
        "INSERT OR IGNORE INTO pages(url,kind,priority,source_id) VALUES(?,?,?,?)",
        (url, kind, priority, key),
    )


def set_state(db, key, value):
    db.execute("INSERT OR REPLACE INTO worker_state VALUES(?,?)", (key, value))


def retry_after_time(value, stamp):
    if not value:
        return stamp
    try:
        return stamp + max(0, int(value))
    except ValueError:
        try:
            return email.utils.parsedate_to_datetime(value).timestamp()
        except (ValueError, TypeError, OverflowError):
            return stamp


def state(db, key):
    row = db.execute("SELECT value FROM worker_state WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def seed(db, folder):
    maps = ET.parse(folder / "sitemap.xml").getroot()
    count = 0
    for sitemap in maps.findall("{*}sitemap"):
        url = sitemap.findtext("{*}loc")
        if not site(url) or not re.fullmatch(
            r"/sitemap/\d+\.xml", urllib.parse.urlsplit(url).path
        ):
            continue
        path = folder / segment(url)
        with (
            path.open("rb") if path.is_file() else gzip.open(str(path) + ".gz", "rb")
        ) as source:
            tree = ET.parse(source).getroot()
        for node in tree.findall("{*}url"):
            loc = node.findtext("{*}loc") or ""
            if not site(loc):
                continue
            count += 1
            key = source_id(loc)
            lang = locale(loc)
            if key:
                localized = {lang: loc}
                for entry in node.findall("{*}link"):
                    ref = entry.get("href", "")
                    if source_id(ref) == key and entry.get("rel") == "alternate":
                        localized[locale(ref)] = ref
                zh, en = localized.get("zh"), localized.get("en")
                page = zh or en
                db.execute(
                    """INSERT INTO items(source_id,slug,page_url,zh_url,en_url,listed,lastmod) VALUES(?,?,?,?,?,1,?)
                 ON CONFLICT(source_id) DO UPDATE SET listed=1,zh_url=coalesce(excluded.zh_url,items.zh_url),
                 en_url=coalesce(excluded.en_url,items.en_url),page_url=coalesce(excluded.zh_url,items.zh_url,excluded.en_url,items.page_url),
                 lastmod=excluded.lastmod""",
                    (key, segment(page), page, zh, en, node.findtext("{*}lastmod")),
                )
                add_page(db, page, "detail", 9, key)
            else:
                route = urllib.parse.urlsplit(loc).path.removeprefix("/zh")
                if route.startswith(("/c/", "/tag/")):
                    refs = {
                        locale(u): u
                        for entry in node.findall("{*}link")
                        if entry.get("rel") == "alternate"
                        for u in [entry.get("href", "")]
                        if site(u)
                        and urllib.parse.urlsplit(u).path.removeprefix("/zh") == route
                    }
                    if refs.get("zh") and refs.get("en"):
                        db.execute(
                            "INSERT OR IGNORE INTO listing_alternates VALUES(?,?)",
                            (refs["zh"], refs["en"]),
                        )
                if route.startswith("/c/"):
                    add_page(db, loc, "category", 1)
                elif route.startswith("/tag/"):
                    add_page(db, loc, "tag", 2)
                elif route == "/guides":
                    add_page(db, loc, "guide-index", 0)
                elif route.startswith("/guides/"):
                    add_page(db, loc, "guide", 5)
                elif route in ("", "/memes", "/trending"):
                    add_page(db, loc, "landing", 0)
        db.commit()
    # Prefer a confirmed localized equivalent. Its English URL remains eligible if the Chinese page fails.
    db.execute(
        "UPDATE pages SET priority=3 WHERE url IN (SELECT en_page FROM listing_alternates) AND state IN ('queued','retry')"
    )
    db.execute("""UPDATE pages SET state='locale-covered' WHERE state IN ('queued','retry') AND url IN
               (SELECT a.en_page FROM listing_alternates a JOIN pages p ON p.url=a.zh_page WHERE p.state='done')""")
    set_state(db, "sitemap_locs", str(count))
    set_state(db, "seeded_at", now())
    db.commit()


class Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.canonical = None
        self.meta = {}
        self.graph = []
        self.cards = {}
        self.links = []
        self.main = False
        self.anchor = None
        self.script = None
        self.script_text = []
        self.heading = []
        self.in_heading = False
        self.image_order = []
        self.sections = []
        self.guide_links = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and a.get("rel") == "canonical":
            self.canonical = a.get("href")
        if tag == "meta" and a.get("content"):
            self.meta[a.get("name") or a.get("property")] = a["content"]
        if tag == "main":
            self.main = True
        if self.main and tag == "h1":
            self.in_heading = True
        if self.main and tag == "section":
            self.sections.append(a.get("id"))
        if tag == "script" and a.get("type") == "application/ld+json":
            self.script = "ld"
            self.script_text = []
        if self.main and tag == "a" and a.get("href"):
            self.anchor = [urllib.parse.urljoin(ROOT, a["href"]), None, None, []]
        if self.anchor and tag == "img":
            self.anchor[1] = a.get("alt")
            self.anchor[2] = a.get("src")

    def handle_data(self, data):
        if self.script:
            self.script_text.append(data)
        if self.in_heading:
            self.heading.append(data)
        if self.anchor:
            self.anchor[3].append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.script:
            try:
                obj = json.loads("".join(self.script_text))
                self.graph.extend(
                    obj.get("@graph", [obj]) if isinstance(obj, dict) else obj
                )
            except (ValueError, TypeError):
                pass
            self.script = None
        if tag == "a" and self.anchor:
            url, alt, thumb, text = self.anchor
            label = " ".join("".join(text).split())
            key = source_id(url)
            if key and thumb:
                title = alt or label
                self.cards.setdefault(key, (url, title, thumb))
                self.image_order.append((key, url, title, thumb))
            if (
                site(url)
                and re.fullmatch(
                    r"/(?:zh/)?guides/[^/]+", urllib.parse.urlsplit(url).path
                )
                and label
            ):
                self.guide_links.append(
                    (url, label, next((s for s in reversed(self.sections) if s), None))
                )
            self.links.append((url, label))
            self.anchor = None
        if tag == "section" and self.sections:
            self.sections.pop()
        if tag == "h1":
            self.in_heading = False
        if tag == "main":
            self.main = False


# The on-page Copy Image button receives the full original URL, while the visible image is a thumbnail.
CARD_URL = re.compile(
    r'\\"id\\":\\"([a-z0-9]{12})\\",\\"url\\":\\"(https[^"\\]+)\\",\\"locale\\"'
)


def save_page(db, raw, expected=None):
    doc = Document()
    doc.feed(raw)
    url = doc.canonical
    if not url or not site(url):
        return False
    if expected and urllib.parse.unquote(urllib.parse.urlsplit(expected).path).rstrip(
        "/"
    ) != urllib.parse.unquote(urllib.parse.urlsplit(url).path).rstrip("/"):
        return False
    kind = next(
        (
            k
            for prefix, k in (
                ("/c/", "category"),
                ("/tag/", "tag"),
                ("/guides/", "guide"),
            )
            if prefix in urllib.parse.urlsplit(url).path
        ),
        None,
    )
    discovered_topics = False
    parent_route = urllib.parse.urlsplit(url).path.removeprefix("/zh")
    if parent_route == "/guides":
        for position, (guide, title, section) in enumerate(doc.guide_links, 1):
            db.execute(
                """INSERT INTO guide_index VALUES(?,?,?,?,?,?) ON CONFLICT(guide_url)
                       DO UPDATE SET title=excluded.title,section=excluded.section,position=excluded.position""",
                (guide, locale(guide), title, section, position, url),
            )
            add_page(db, guide, "guide", 5)
    if parent_route in ("", "/", "/memes", "/trending") or kind in ("tag", "category"):
        for href, label in doc.links:
            if site(href) and re.fullmatch(
                r"/(?:zh/)?tag/[^/]+", urllib.parse.urlsplit(href).path
            ):
                clean = urllib.parse.quote(href, safe=":/%-._~")
                add_page(db, clean, "tag", 2 if locale(clean) == "zh" else 3)
                discovered_topics = True
    guide_title = None
    if kind == "guide":
        article = next(
            (entry for entry in doc.graph if entry.get("@type") == "Article"), {}
        )
        guide_title = " ".join("".join(doc.heading).split()) or article.get("headline")
        if not guide_title or not article:
            return False
        db.execute(
            """INSERT INTO guides VALUES(?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET
          title=excluded.title,displayed_images=excluded.displayed_images,updated_at=excluded.updated_at""",
            (url, segment(url), locale(url), guide_title, len(doc.image_order), now()),
        )
        db.execute("DELETE FROM guide_images WHERE guide_url=?", (url,))
        db.execute(
            "DELETE FROM memberships WHERE collection_url=? AND collection_type='guide'",
            (url,),
        )
        db.executemany(
            "INSERT INTO guide_images VALUES(?,?,?,?,?,?)",
            [
                (url, position, key, detail, title, thumb)
                for position, (key, detail, title, thumb) in enumerate(
                    doc.image_order, 1
                )
            ],
        )
    urls = {i: v for i, v in CARD_URL.findall(raw) if original_url(v, i)}
    for pos, (key, (page, title, thumb)) in enumerate(doc.cards.items(), 1):
        media = urls.get(key)
        if not media:
            if kind == "guide":
                db.execute(
                    "INSERT OR IGNORE INTO items(source_id,slug,page_url,title,thumbnail_url) VALUES(?,?,?,?,?)",
                    (key, segment(page), page, title, thumb),
                )
                db.execute(
                    "INSERT OR IGNORE INTO memberships VALUES(?,?,?,?,?)",
                    (key, url, kind, segment(url), pos),
                )
                if not db.execute(
                    "SELECT image_url FROM items WHERE source_id=?", (key,)
                ).fetchone()[0]:
                    add_page(db, page, "detail", 9, key)
            continue
        group = segment(url) if kind == "category" else None
        ext = Path(urllib.parse.urlsplit(media).path).suffix.lower()
        db.execute(
            """INSERT INTO items(source_id,slug,page_url,title,image_url,thumbnail_url,category,suffix,locale,metadata_state,updated_at)
         VALUES(?,?,?,?,?,?,?,?,?,'card',?) ON CONFLICT(source_id) DO UPDATE SET
         title=CASE WHEN items.title IS NULL OR (items.metadata_state!='detail' AND excluded.locale='zh') THEN excluded.title ELSE items.title END,
         image_url=coalesce(items.image_url,excluded.image_url),thumbnail_url=coalesce(items.thumbnail_url,excluded.thumbnail_url),
         suffix=coalesce(items.suffix,excluded.suffix),category=coalesce(items.category,excluded.category),
         locale=coalesce(items.locale,excluded.locale),metadata_state=CASE WHEN items.metadata_state='detail' THEN 'detail' ELSE 'card' END,
         updated_at=excluded.updated_at""",
            (
                key,
                segment(page),
                page,
                title,
                media,
                thumb,
                group,
                ext,
                locale(page),
                now(),
            ),
        )
        db.execute(
            "UPDATE pages SET state='covered-card' WHERE source_id=? AND kind='detail' AND state IN ('queued','retry')",
            (key,),
        )
        if kind:
            db.execute(
                """INSERT INTO memberships VALUES(?,?,?,?,?)
             ON CONFLICT(source_id,collection_url) DO UPDATE SET position=excluded.position""",
                (key, url, kind, segment(url), pos),
            )
        # The sitemap bounds the detail crawl. A visible tile outside it is catalogued as a card.
    obj = next((j for j in doc.graph if j.get("@type") == "ImageObject"), None)
    key = source_id(url)
    if key:
        if not obj or not obj.get("name"):
            return False
        media = original_url(obj.get("contentUrl"), key) or urls.get(key)
        if not media:
            # Markdown-copy markup sometimes publishes the original PNG while the display/JSON-LD image is WebP.
            found = re.search(
                r"https://gpic\.code-nav\.cn/memecub/public/"
                + re.escape(key)
                + r"\.(?:jpe?g|png|webp|gif|avif|svg)(?![\w.-])",
                raw,
                re.IGNORECASE,
            )
            if found:
                media = original_url(found.group(0), key)
        if not media:
            return False
        crumb = next((j for j in doc.graph if j.get("@type") == "BreadcrumbList"), {})
        group = next(
            (
                segment(i["item"])
                for i in crumb.get("itemListElement", [])
                if isinstance(i.get("item"), str) and "/c/" in i["item"]
            ),
            None,
        )
        author = obj.get("creator") or obj.get("author") or {}
        author = (
            author.get("name")
            if isinstance(author, dict)
            else author
            if isinstance(author, str)
            else None
        )
        info = doc.meta.get("description", "")
        commercial = (
            0
            if any(
                x in info.lower()
                for x in (
                    "不可商用",
                    "禁止商用",
                    "非商用",
                    "非商业",
                    "仅限个人",
                    "non-commercial",
                    "noncommercial",
                    "not for commercial use",
                    "personal use only",
                )
            )
            else 1
            if any(
                x in info.lower()
                for x in (
                    "可商用",
                    "commercial use allowed",
                    "commercial use permitted",
                )
            )
            else None
        )
        candidates = [
            (href, label)
            for href, label in doc.links
            if href.startswith("https://")
            and urllib.parse.urlsplit(href).hostname
            not in ("memecub.com", "gpic.code-nav.cn")
            and href != obj.get("license")
        ]
        upstream = next(
            (
                href
                for href, label in candidates
                if author and author.lower() in label.lower()
            ),
            None,
        )
        if not upstream:
            upstream = next(
                (
                    href
                    for href, label in candidates
                    if urllib.parse.urlsplit(href).hostname in label
                ),
                None,
            )
        for tag_url, label in doc.links:
            if site(tag_url) and re.fullmatch(
                r"/(?:zh/)?tag/[^/]+", urllib.parse.urlsplit(tag_url).path
            ):
                db.execute(
                    "INSERT OR IGNORE INTO memberships VALUES(?,?,?,?,NULL)",
                    (key, tag_url, "tag", segment(tag_url)),
                )
        db.execute(
            "INSERT OR IGNORE INTO items(source_id,slug,page_url) VALUES(?,?,?)",
            (key, segment(url), url),
        )
        db.execute(
            """UPDATE items SET title=?,image_url=?,thumbnail_url=?,category=coalesce(?,category),
        author=?,license_url=?,credit=?,description=?,width=?,height=?,media_type=?,suffix=?,
        upstream_url=?,commercial=?,locale=?,metadata_state='detail',updated_at=? WHERE source_id=?""",
            (
                obj["name"],
                media,
                obj.get("thumbnailUrl"),
                group,
                author,
                obj.get("license"),
                obj.get("creditText") or obj.get("copyrightNotice"),
                obj.get("description"),
                obj.get("width"),
                obj.get("height"),
                mimetypes.guess_type(media)[0] or obj.get("encodingFormat"),
                Path(urllib.parse.urlsplit(media).path).suffix.lower(),
                upstream,
                commercial,
                locale(url),
                now(),
                key,
            ),
        )
    if (
        key
        or doc.cards
        or discovered_topics
        or guide_title
        or (parent_route == "/guides" and doc.guide_links)
    ):
        db.execute(
            "UPDATE pages SET state='done',checked_at=?,error=NULL WHERE url=?",
            (now(), url),
        )
        if kind and locale(url) == "zh":
            db.execute(
                "UPDATE pages SET state='locale-covered' WHERE url=(SELECT en_page FROM listing_alternates WHERE zh_page=?) AND state IN ('queued','retry')",
                (url,),
            )
        return True
    return False


class SameHost(urllib.request.HTTPRedirectHandler):
    robot = None

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not site(newurl) or (self.robot and not self.robot.can_fetch(AGENT, newurl)):
            raise ValueError("outside the permitted public website")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_response(opener, url):
    if not site(url):
        raise ValueError("non-public URL")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": AGENT,
            "Accept-Encoding": "gzip",
            "Accept": "text/html, text/plain, application/xml",
        },
    )
    with opener.open(req, timeout=18) as r:
        size = 12 * 1024 * 1024
        b = r.read(size + 1)
        if len(b) > size:
            raise ValueError("oversized page")
        if r.headers.get("Content-Encoding", "").lower() == "gzip":
            b = gzip.decompress(b)
        if len(b) > size:
            raise ValueError("oversized decoded page")
        return b.decode("utf-8")


class PublicWebsite:
    """Reuse HTTPS connections when Requests is installed; keep a standard-library fallback."""

    def __init__(self):
        tls = ssl.create_default_context()
        if not tls.get_ca_certs() and Path("/etc/ssl/cert.pem").is_file():
            tls.load_verify_locations("/etc/ssl/cert.pem")
        self.redirects = SameHost()
        self.opener = urllib.request.build_opener(
            self.redirects, urllib.request.HTTPSHandler(context=tls)
        )
        try:
            import requests
        except ImportError:
            self.requests = None
            return
        self.requests = requests
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": AGENT,
                "Accept-Encoding": "gzip",
                "Accept": "text/html, text/plain, application/xml",
            }
        )
        self.session.cookies.clear()
        self.robot = None

    def read(self, url):
        if not self.requests:
            return read_response(self.opener, url)
        for _ in range(4):
            if not site(url) or (self.robot and not self.robot.can_fetch(AGENT, url)):
                raise ValueError("Redirect is not a permitted public page")
            try:
                with self.session.get(
                    url, timeout=(8, 18), allow_redirects=False, stream=True
                ) as res:
                    if 300 <= res.status_code < 400:
                        url = urllib.parse.urljoin(url, res.headers.get("Location", ""))
                        continue
                    if res.status_code >= 400:
                        raise urllib.error.HTTPError(
                            url, res.status_code, res.reason, res.headers, None
                        )
                    body = bytearray()
                    for chunk in res.iter_content(chunk_size=65536):
                        body.extend(chunk)
                        if len(body) > 12 * 1024 * 1024:
                            raise ValueError("oversized page")
                    return body.decode("utf-8")
            except self.requests.RequestException as exc:
                raise urllib.error.URLError(str(exc)) from exc
        raise ValueError("too many redirects")


def crawl(db, delay, limit, enrich=False):
    if state(db, "pause"):
        raise SystemExit("Paused after a service signal: " + state(db, "pause"))
    website = PublicWebsite()
    robot = urllib.robotparser.RobotFileParser(ROOT + "/robots.txt")
    try:
        robot.parse(website.read(ROOT + "/robots.txt").splitlines())
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 429):
            with db:
                set_state(db, "pause", f"HTTP {exc.code} on robots.txt at {now()}")
        raise
    website.robot = robot
    website.redirects.robot = robot
    pace = max(
        1.0,
        delay,
        float(state(db, "minimum_delay") or 0),
        float(robot.crawl_delay(AGENT) or 0),
    )
    fails = 0
    with db:
        db.execute("""UPDATE pages SET state='covered-card' WHERE kind='detail' AND state IN ('queued','retry')
                   AND source_id IN (SELECT source_id FROM download_queue)""")
        set_state(db, "running_since", now())
        set_state(
            db,
            "last_transport",
            "pooled HTTPS with gzip" if website.requests else "HTTPS with gzip",
        )
    last_request = time.monotonic()
    completed_requests = 0
    while completed_requests < limit:
        if state(db, "stop_requested") == "1":
            with db:
                set_state(db, "stop_requested", "0")
            return "operator-stop"
        row = db.execute(
            """SELECT p.url,p.kind,p.source_id FROM pages p WHERE p.state IN ('queued','retry') AND p.next_try<=?
           ORDER BY p.priority,p.rowid LIMIT 1""",
            (time.time(),),
        ).fetchone()
        if not row and enrich:
            # Original-address coverage wins. Extra detail calls are elective, for per-image provenance.
            with db:
                db.execute("""INSERT OR IGNORE INTO pages(url,kind,source_id,priority,state)
                           SELECT page_url,'detail',source_id,10,'covered-card' FROM items WHERE metadata_state='card' AND listed=0""")
            row = db.execute(
                """SELECT p.url,p.kind,p.source_id FROM pages p JOIN items i ON i.source_id=p.source_id
                 WHERE p.kind='detail' AND p.state='covered-card' AND i.metadata_state='card' AND p.next_try<=?
                 ORDER BY p.priority,p.rowid LIMIT 1""",
                (time.time(),),
            ).fetchone()
        if not row:
            pending = db.execute(
                "SELECT MIN(next_try) FROM pages WHERE state='retry'"
            ).fetchone()[0]
            if pending is not None:
                time.sleep(min(30, max(1, pending - time.time())))
                continue
            return "queue-exhausted"
        url, kind, key = row
        if not robot.can_fetch(AGENT, url):
            with db:
                db.execute(
                    "UPDATE pages SET state='robots',checked_at=? WHERE url=?",
                    (now(), url),
                )
            continue
        time.sleep(max(0, pace - (time.monotonic() - last_request)))
        last_request = time.monotonic()
        completed_requests += 1
        code = None
        error = None
        status = "done"
        retry_at = time.time() + 900
        try:
            raw = website.read(url)
            code = 200
            with db:
                if not save_page(db, raw, url):
                    status = "no-metadata"
            fails = 0
        except urllib.error.HTTPError as ex:
            code = ex.code
            error = str(ex)
            after = ex.headers.get("Retry-After", "")
            retry_at = max(retry_at, retry_after_time(after, time.time()))
            if code in (401, 403, 429):
                status = "blocked"
                with db:
                    if code == 429:
                        cool = int(state(db, "rate_limit_count") or 0) + 1
                        soonest = max(
                            retry_at, time.time() + 1800 * (2 ** min(5, cool - 1))
                        )
                        set_state(db, "rate_limit_count", str(cool))
                        set_state(db, "rate_retry_at", str(soonest))
                    set_state(
                        db,
                        "pause",
                        f"HTTP {code} {now()} on {url}, Retry-After={ex.headers.get('Retry-After', '')}",
                    )
            elif code in (404, 410):
                status = "gone"
            else:
                status = "retry"
                fails += 1
        except (OSError, ValueError, EOFError) as ex:
            error = type(ex).__name__ + ": " + str(ex)
            status = "retry"
            fails += 1
        with db:
            db.execute(
                "UPDATE pages SET state=?,attempts=attempts+1,next_try=?,http_status=?,error=?,checked_at=? WHERE url=?",
                (status, retry_at if status == "retry" else 0, code, error, now(), url),
            )
            if (
                status in ("gone", "no-metadata")
                and kind == "detail"
                and key
                and locale(url) == "zh"
            ):
                fallback = db.execute(
                    "SELECT en_url FROM items WHERE source_id=?", (key,)
                ).fetchone()
                if fallback and fallback[0]:
                    add_page(db, fallback[0], "detail", 9, key)
        with db:
            set_state(db, "last_page_at", now())
            set_state(db, "run_requests", str(completed_requests))
        print(
            json.dumps(
                {
                    "request": completed_requests,
                    "kind": kind,
                    "status": status,
                    "http": code,
                    "url": url,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
        if status == "blocked":
            return "service-block"
        if fails >= 3:
            return "network-backoff"
    return "budget-exhausted"


def inventory_status(db):
    return {
        "worker": dict(db.execute("SELECT key,value FROM worker_state")),
        "items": dict(
            db.execute(
                "SELECT metadata_state,count(*) FROM items GROUP BY metadata_state"
            )
        ),
        "pages": [
            dict(zip(("kind", "state", "count"), row))
            for row in db.execute(
                "SELECT kind,state,count(*) FROM pages GROUP BY kind,state"
            )
        ],
        "guide_titles": dict(
            db.execute("SELECT locale,count(*) FROM guide_index GROUP BY locale")
        ),
    }


def run_tracked(db, args):
    if state(db, "pause"):
        raise SystemExit("Paused after a service signal: " + state(db, "pause"))
    reason = "unexpected-exit"
    with db:
        for key, value in [
            ("worker_status", "running"),
            ("pid", str(os.getpid())),
            ("running_since", now()),
            ("run_budget", str(args.crawl)),
            ("run_requests", "0"),
        ]:
            set_state(db, key, value)
    previous = signal.getsignal(signal.SIGTERM)

    def end_gracefully(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, end_gracefully)
    try:
        reason = crawl(db, args.delay, max(args.crawl, 0), args.enrich_metadata)
    except KeyboardInterrupt:
        reason = "operator-stop"
    finally:
        signal.signal(signal.SIGTERM, previous)
        with db:
            set_state(
                db, "worker_status", "idle" if reason == "queue-exhausted" else "paused"
            )
            set_state(db, "exit_reason", state(db, "pause") or reason)
            set_state(db, "exited_at", now())
            set_state(db, "pid", "")
        print("worker:", reason, flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=HERE / "site-inventory.sqlite")
    p.add_argument(
        "--status",
        action="store_true",
        help="Read counts and the last recorded worker state while a sync is running",
    )
    p.add_argument(
        "--maps", type=Path, help="Seed using previously saved sitemap index and shards"
    )
    p.add_argument(
        "--html",
        type=Path,
        nargs="*",
        help="Ingest saved public HTML files without network access",
    )
    p.add_argument(
        "--crawl",
        type=int,
        default=0,
        help="Maximum number of ordinary public page requests in this run",
    )
    p.add_argument("--delay", type=float, default=1.25)
    p.add_argument(
        "--enrich-metadata",
        action="store_true",
        help="After original URLs have been covered, fetch missing per-image rights and credits from public detail pages",
    )
    args = p.parse_args()
    if args.status:
        with contextlib.closing(
            sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            print(json.dumps(inventory_status(db), ensure_ascii=False))
        return
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with open(str(args.db) + ".worker.lock", "a") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(
                "The existing inventory worker already holds this database lock."
            )
        with contextlib.closing(sqlite3.connect(args.db, timeout=20)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA busy_timeout=20000")
            db.executescript(SCHEMA)
            if args.maps:
                seed(db, args.maps)
            if args.html:
                for file in args.html:
                    with db:
                        save_page(db, file.read_text(encoding="utf-8"))
            if args.crawl:
                run_tracked(db, args)
            print(
                "inventory:",
                db.execute(
                    "SELECT metadata_state,count(*) FROM items GROUP BY metadata_state"
                ).fetchall(),
                flush=True,
            )


if __name__ == "__main__":
    main()
