"""Local web-demo media index. Its SQLite file is independent of user accounts.

ingest() accepts a stream of catalog dictionaries with a public local src.
ingest_manifest() additionally checks the asset files in a downloaded manifest.
Readers never initialize a missing database. marker() changes on committed changes.
"""
import hashlib
import json
import re
import sqlite3
import unicodedata
import uuid
from contextlib import closing, contextmanager
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "reference-demo.sqlite3"
_MULTI = ("aliases", "demo_collections", "categories", "tags", "tags_en")
# Path, origin, permissions and proof must describe the same selected image.
_MEDIA_FIELDS = (
    "src", "width", "height", "kind", "original_asset_url", "source_url", "source_collection",
    "author", "license", "license_url", "commercial", "commercial_use", "attribution_required",
    "credit", "local_demo_only", "ai_generated", "asset_sha256", "reference_sha256",
    "reference_rgba_sha256", "reference_match", "reference_media_url", "reference_evidence",
)
_HASH = re.compile(r"[a-f0-9]{64}", re.I)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS demo_info(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS demo_item(
    n INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL, category TEXT NOT NULL, search_text TEXT NOT NULL, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS demo_kind ON demo_item(kind,n);
CREATE INDEX IF NOT EXISTS demo_category ON demo_item(category,n);
CREATE TABLE IF NOT EXISTS demo_alias(
    alias TEXT PRIMARY KEY, n INTEGER NOT NULL REFERENCES demo_item(n) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS demo_alias_owner ON demo_alias(n);
CREATE TABLE IF NOT EXISTS demo_term(
    n INTEGER NOT NULL REFERENCES demo_item(n) ON DELETE CASCADE,
    field TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(n,field,value)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS demo_term_lookup ON demo_term(field,value,n);
"""


def _fold(value):
    return unicodedata.normalize("NFKC", str(value or "")).strip().casefold()


def _strings(values):
    if isinstance(values, str):
        values = [values]
    return list(dict.fromkeys(v.strip() for v in (values or []) if isinstance(v, str) and v.strip()))


def _slug(value):
    if not isinstance(value, str):
        return ""
    value = unquote(value).strip()
    if value in (".", "..") or len(value) > 400:
        return ""
    return value if re.fullmatch(r"[\w.~-]+", value) else ""


def _aliases(item):
    keys = [item.get("id"), item.get("reference_id")]
    for key in ("reference_url", "reference_slug"):
        value = item.get(key)
        if isinstance(value, str):
            keys.append(urlsplit(value).path.rstrip("/").split("/")[-1])
    keys.extend(_strings(item.get("aliases")))
    return list(dict.fromkeys(k for k in map(_slug, keys) if k))


def _identities(item):
    values = ["slug:" + alias for alias in _aliases(item)]
    sha = item.get("asset_sha256") or ""
    if isinstance(sha, str) and _HASH.fullmatch(sha):
        values.append("sha:" + sha.lower())
    return values


def _local_source(row):
    src = row.get("src")
    if not isinstance(src, str):
        raise ValueError("A public local src is required")
    parsed = urlsplit(src)
    decoded = unquote(parsed.path)
    parts = PurePosixPath(decoded).parts
    if (parsed.scheme or parsed.netloc or not decoded.startswith("/") or decoded.startswith("//")
            or len(parts) < 2 or ".." in parts or "\\" in decoded or parts[1] in {"api", "media"}
            or any(bit.startswith(".") for bit in parts)):
        raise ValueError("Expected a public local image path for " + str(row.get("id", "")))
    return decoded


def _normalize(row):
    if not isinstance(row, dict) or not _slug(row.get("id")):
        raise ValueError("Each asset needs a valid id")
    if not isinstance(row.get("title"), str) or not row["title"].strip():
        raise ValueError("Each asset needs a title")
    _local_source(row)
    item = dict(row)
    item["id"] = _slug(row["id"])
    for field in _MULTI:
        if field in item:
            item[field] = _strings(item[field])
    collections = _strings(item.get("demo_collections")) + _strings(item.get("reference_collection"))
    if isinstance(item.get("reference_positions"), dict):
        collections.extend(_strings(list(item["reference_positions"])))
    if collections:
        item["demo_collections"] = list(dict.fromkeys(collections))
    item["aliases"] = [alias for alias in _aliases(item) if alias != item["id"]]
    return item


def _combine(first, incoming, *, prefer_first=False):
    # A base-library card or a previously verified official file retains its public path and rights.
    old_verified = first.get("reference_match") in {"identical-bytes", "identical-pixels"}
    new_verified = incoming.get("reference_match") in {"identical-bytes", "identical-pixels"}
    keep = prefer_first or old_verified and not new_verified
    primary, secondary = (first, incoming) if keep else (incoming, first)
    result = {**secondary, **{k: v for k, v in primary.items() if v is not None and v != ""}}
    result["id"] = first["id"]
    media = incoming if prefer_first and new_verified and not old_verified else primary
    sha = first.get("asset_sha256")
    if sha and sha == incoming.get("asset_sha256"):
        for candidate in (first, incoming):
            if candidate.get("reference_match") and not candidate.get("local_demo_only"):
                media = candidate
                break
    # A previously verified pixel match can be replaced by the exact published file.
    # Keep that choice when replaying the older record in either order.
    for exact, visual in ((first, incoming), (incoming, first)):
        source_sha = exact.get("reference_sha256")
        if (source_sha and exact.get("reference_match") == "identical-bytes"
                and visual.get("reference_match") == "identical-pixels"
                and source_sha == visual.get("reference_sha256") == exact.get("asset_sha256")):
            media = exact
            break
    for key in _MEDIA_FIELDS:
        if key in media:
            result[key] = media[key]
        else:
            result.pop(key, None)
    positions = dict(first.get("reference_positions") or {})
    for topic, rank in (incoming.get("reference_positions") or {}).items():
        old_rank = positions.get(topic)
        positions[topic] = min(rank, old_rank) if isinstance(rank, int) and isinstance(old_rank, int) else rank
    if positions:
        result["reference_positions"] = positions
    for key in _MULTI:
        values = _strings(first.get(key)) + _strings(incoming.get(key))
        if key == "aliases":
            values += _aliases(first) + _aliases(incoming)
        if key == "demo_collections":
            values += _strings(first.get("reference_collection")) + _strings(incoming.get("reference_collection"))
        if values:
            result[key] = [v for v in dict.fromkeys(values) if key != "aliases" or v != result["id"]]
    return result


@contextmanager
def _reader(path):
    path = Path(path)
    if not path.is_file():
        yield None
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        # A first-time ingest may have created the file before publishing the schema.
        ready = db.execute("SELECT 1 FROM sqlite_master WHERE name='demo_info'").fetchone()
        yield db if ready else None


def marker(db_path=DEFAULT_PATH):
    """A cheap, hashable revision for the main catalog cache, including when the DB is absent."""
    with _reader(db_path) as db:
        row = db and db.execute("SELECT value FROM demo_info WHERE key='revision'").fetchone()
        return row[0] if row else None


revision = marker


def _prepare(db):
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(_SCHEMA)
    recorded = db.execute("SELECT value FROM demo_info WHERE key='trigram'").fetchone()
    if recorded is not None:
        return recorded[0] == "1"
    try:
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS demo_search USING fts5(text, tokenize='trigram')")
        enabled = True
    except sqlite3.OperationalError as err:
        if not any(x in str(err).lower() for x in ("no such tokenizer", "no such module")):
            raise
        enabled = False
    db.execute("INSERT OR IGNORE INTO demo_info VALUES('trigram',?)", ("1" if enabled else "0",))
    return enabled


def _search_text(item):
    fields = ["title", "title_en", "alt", "alt_en", "scene", "scene_en", "category", "category_en", "author"]
    return _fold(" ".join([str(item.get(k) or "") for k in fields]
                          + _strings(item.get("tags")) + _strings(item.get("tags_en"))
                          + _strings(item.get("demo_collections"))))


def ingest(db_path, items):
    """Upsert a batch atomically; an identical replay leaves the revision and row order intact.

    Duplicate reference IDs, original slugs and identical SHA-256 hashes share a row.
    The earliest canonical slug survives and all known slugs remain detail aliases.
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    counts = {"inserted": 0, "updated": 0, "unchanged": 0, "merged": 0}
    with closing(sqlite3.connect(path, timeout=30, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        fts = _prepare(db)
        db.execute("BEGIN IMMEDIATE")
        try:
            for raw in items:
                item = _normalize(raw)
                keys = _identities(item)
                sql_args = ",".join("?" for _ in keys)
                matches = db.execute(
                    "SELECT n,data FROM demo_item WHERE n IN "
                    "(SELECT n FROM demo_alias WHERE alias IN (" + sql_args + ")) ORDER BY n", keys
                ).fetchall()
                if matches:
                    old = json.loads(matches[0]["data"])
                    combined = old
                    for match in matches[1:]:
                        combined = _combine(combined, json.loads(match["data"]))
                    item = _combine(combined, item)
                    row_id = matches[0]["n"]
                    if len(matches) == 1 and item == old:
                        counts["unchanged"] += 1
                        continue
                    # Keep historical hashes when an incoming record joins two existing records.
                    for match in matches[1:]:
                        stale = match["n"]
                        db.execute("UPDATE demo_alias SET n=? WHERE n=?", (row_id, stale))
                        if fts:
                            db.execute("DELETE FROM demo_search WHERE rowid=?", (stale,))
                        db.execute("DELETE FROM demo_item WHERE n=?", (stale,))
                        counts["merged"] += 1
                    counts["updated"] += 1
                else:
                    row_id = None
                    counts["inserted"] += 1
                data = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
                text = _search_text(item)
                values = (_fold(item.get("kind")), _fold(item.get("category")), text, data)
                if row_id is None:
                    row_id = db.execute("INSERT INTO demo_item(slug,kind,category,search_text,data) VALUES(?,?,?,?,?)",
                                        (item["id"], *values)).lastrowid
                else:
                    db.execute("UPDATE demo_item SET kind=?,category=?,search_text=?,data=? WHERE n=?", (*values, row_id))
                    db.execute("DELETE FROM demo_term WHERE n=?", (row_id,))
                    if fts:
                        db.execute("DELETE FROM demo_search WHERE rowid=?", (row_id,))
                db.executemany("INSERT OR IGNORE INTO demo_alias(alias,n) VALUES(?,?)",
                               ((key, row_id) for key in set(keys + _identities(item))))
                for field, terms in [
                    ("collection", _strings(item.get("demo_collections"))),
                    ("tag", _strings(item.get("tags")) + _strings(item.get("tags_en"))),
                    ("category", _strings(item.get("categories")) + _strings(item.get("category"))),
                ]:
                    db.executemany("INSERT OR IGNORE INTO demo_term(n,field,value) VALUES(?,?,?)",
                                   ((row_id, field, _fold(term)) for term in terms))
                if fts:
                    db.execute("INSERT INTO demo_search(rowid,text) VALUES(?,?)", (row_id, text))
            if counts["inserted"] or counts["updated"]:
                db.execute("INSERT OR REPLACE INTO demo_info(key,value) VALUES('revision',?)", (uuid.uuid4().hex,))
            db.commit()
        except BaseException:
            db.rollback()
            raise
    return counts


def ingest_manifest(db_path, manifest_path, public_root):
    """Load a local JSON array, {items:[...]} object or streaming .jsonl/.ndjson manifest.

    Reject missing/outside-public files and mismatched advertised hashes before committing.
    """
    path, root = Path(manifest_path), Path(public_root).resolve()

    def checked(stream):
        for row in stream:
            image = (root / _local_source(row).lstrip("/")).resolve()
            if not image.is_relative_to(root) or not image.is_file():
                raise ValueError("Missing public asset: " + row["src"])
            with image.open("rb") as file:
                sha = hashlib.sha256()
                for chunk in iter(lambda: file.read(1024 * 1024), b""):
                    sha.update(chunk)
                digest = sha.hexdigest()
            if row.get("asset_sha256") and row["asset_sha256"].lower() != digest:
                raise ValueError("File SHA-256 mismatch for " + row["id"])
            yield {**row, "asset_sha256": digest}

    with path.open(encoding="utf-8") as source:
        if path.suffix.lower() in {".jsonl", ".ndjson"}:
            rows = (json.loads(line) for line in source if line.strip())
        else:
            rows = json.load(source)
            if isinstance(rows, dict):
                rows = rows["items"]
        return ingest(db_path, checked(rows))


def find(db_path, slug):
    alias = _slug(slug)
    if not alias:
        return None
    with _reader(db_path) as db:
        row = db and db.execute("SELECT data FROM demo_item JOIN demo_alias USING(n) WHERE alias=?",
                                ("slug:" + alias,)).fetchone()
        return json.loads(row[0]) if row else None


def browse(db_path, *, q="", category="", kind="", collection="", tag="", limit=48, offset=0):
    limit = max(0, min(250, int(limit)))
    offset = max(0, int(offset))
    result = {"items": [], "total": 0, "offset": offset, "limit": limit}
    with _reader(db_path) as db:
        if db is None:
            return result
        db.execute("BEGIN")
        clauses, args = [], []
        for field, value in [("category", category), ("collection", collection), ("tag", tag)]:
            if value:
                clauses.append("n IN (SELECT n FROM demo_term WHERE field=? AND value=?)")
                args.extend((field, _fold(value)))
        if kind:
            clauses.append("kind=?")
            args.append(_fold(kind))
        query = _fold(q)
        if query:
            ft = db.execute("SELECT value FROM demo_info WHERE key='trigram'").fetchone()
            if len(query) >= 3 and ft and ft[0] == "1":
                clauses.append("n IN (SELECT rowid FROM demo_search WHERE demo_search MATCH ?)")
                args.append('"' + query.replace('"', '""') + '"')
            else:
                clauses.append("instr(search_text,?)>0")
                args.append(query)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        result["total"] = db.execute("SELECT count(*) FROM demo_item" + where, args).fetchone()[0]
        rows = db.execute("SELECT data FROM demo_item" + where + " ORDER BY n LIMIT ? OFFSET ?", (*args, limit, offset))
        result["items"] = [json.loads(row[0]) for row in rows]
        return result


def merge(base_items, db_path):
    """Return the complete ordered catalog, coalescing identical sources into base cards.

    Existing base IDs win. If multiple existing cards share an identity all their slugs
    survive in aliases. Unique demo entries follow in first-import order.
    """
    with _reader(db_path) as db:
        if db is None:
            return list(base_items)
        output, identity_map = [], {}
        def add(item, base):
            keys = _identities(item)
            found = sorted({identity_map[key] for key in keys if key in identity_map})
            if not found:
                index = len(output)
                output.append((item, base, set(keys)))
            else:
                index = found[0]
                old, was_base, known = output[index]
                for duplicate in found[1:]:
                    extra, extra_base, extra_keys = output[duplicate]
                    old = _combine(old, extra, prefer_first=was_base)
                    was_base |= extra_base
                    known.update(extra_keys)
                    output[duplicate] = None
                known.update(keys)
                item = _combine(old, item, prefer_first=was_base)
                output[index] = (item, was_base or base, known)
                keys = known
            for key in keys:
                identity_map[key] = index
        for item in base_items:
            add(item, True)
        for row in db.execute("SELECT data FROM demo_item ORDER BY n"):
            add(json.loads(row[0]), False)
        return [row[0] for row in output if row is not None]
