"""Store the category cards that a public web page actually rendered, in their original order."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.robotparser
from datetime import datetime
from pathlib import Path

from inventory import (
    HERE,
    ROOT,
    SCHEMA,
    add_page,
    image_url,
    locale,
    original_url,
    segment,
    source_id,
)

ARCHIVE = HERE / "visible/category-pages"


def audit_sequence(db, batch):
    if not batch["cards"]:
        return None
    url = batch["collection_url"]
    current = [c["source_id"] for c in batch["cards"]]
    recent = db.execute(
        """SELECT start_position,end_position,page_number,manifest FROM category_page_captures
                     WHERE collection_url=? AND page_number<? AND end_position>=start_position
                     ORDER BY page_number DESC LIMIT 2""",
        (url, batch["page_number"]),
    ).fetchall()
    repeated = []
    for start, end, page, _ in recent:
        if end - start + 1 != len(current):
            break
        ids = [
            r[0]
            for r in db.execute(
                """SELECT source_id FROM category_page_cards WHERE collection_url=?
                                     AND position BETWEEN ? AND ? ORDER BY position""",
                (url, start, end),
            )
        ]
        if ids != current:
            break
        repeated.append(page)
    over = (
        isinstance(batch.get("source_total"), int)
        and batch["end_position"] > batch["source_total"]
    )
    if repeated or over:
        result = {
            "observed_at": batch["observed_at"],
            "collection_url": url,
            "page_number": batch["page_number"],
            "end_position": batch["end_position"],
            "reported_total": batch.get("source_total"),
            "same_ordered_page_as": repeated,
            "batch_sha256": hashlib.sha256(" ".join(current).encode()).hexdigest(),
            "receipts": batch.get("receipts", []),
            "hold": len(repeated) >= 2,
        }
        return result
    return None


def compare_languages(db):
    """Compare material IDs in their actual source order, keeping unobserved positions unknown."""
    map_file = ARCHIVE / "source-map.json"
    urls = json.loads(map_file.read_text())["categories"] if map_file.exists() else []
    groups = sorted({segment(url) for url in urls})
    report = {}
    for group in groups:
        snapshots = {}
        ranks = {}
        for language, prefix in (("zh", "/zh/c/"), ("en", "/c/")):
            url = ROOT + prefix + group
            rows = db.execute(
                "SELECT position,source_id,original_url FROM category_page_cards WHERE collection_url=? ORDER BY position",
                (url,),
            ).fetchall()
            terminal = (
                db.execute(
                    "SELECT 1 FROM category_page_captures WHERE collection_url=? AND terminal=1",
                    (url,),
                ).fetchone()
                is not None
            )
            last = db.execute(
                """SELECT e.source_total FROM category_page_evidence e JOIN category_page_captures c
                               USING(collection_url,start_position) WHERE collection_url=? AND e.source_total IS NOT NULL
                               ORDER BY c.observed_at DESC LIMIT 1""",
                (url,),
            ).fetchone()
            ranks[language] = {pos: sid for pos, sid, _ in rows}
            snapshots[language] = {
                "observed": len(rows),
                "distinct_ids": len(set(ranks[language].values())),
                "original_urls": sum(bool(r[2]) for r in rows),
                "terminal": terminal,
                "contiguous": all(pos == n for n, (pos, _, __) in enumerate(rows, 1)),
                "source_total": last[0] if last else None,
            }
        zh, en = ranks["zh"], ranks["en"]
        shared = sorted(zh.keys() & en.keys())
        differences = [n for n in shared if zh[n] != en[n]]
        both = all(v["terminal"] and v["contiguous"] for v in snapshots.values())
        label = (
            "different"
            if differences or both and len(zh) != len(en)
            else "identical"
            if both
            else "incomplete"
        )
        different = ([differences[0]] if differences else []) or (
            sorted(zh.keys() ^ en.keys())[:1] if both else []
        )
        report[group] = {
            **snapshots,
            "language_order": label,
            "compared_positions": len(shared),
            "different_positions": len(differences)
            + (len(zh.keys() ^ en.keys()) if both else 0),
            "first_difference": (
                {
                    "position": different[0],
                    "zh": zh.get(different[0]),
                    "en": en.get(different[0]),
                }
                if different
                else None
            ),
        }
    return report


def browser_runtime():
    """Use installed Node modules only, including locally cached npm-exec installations."""
    node = shutil.which("node") or str(Path.home() / ".local/bin/node")
    if not Path(node).is_file():
        raise SystemExit("The installed Node.js runtime is unavailable")
    cache = Path(
        os.environ.get("npm_config_cache")
        or os.environ.get("NPM_CONFIG_CACHE")
        or Path.home() / ".npm"
    )
    cached = sorted(
        (cache / "_npx").glob("*/node_modules/playwright/package.json"),
        key=lambda manifest: manifest.stat().st_mtime,
        reverse=True,
    )
    paths = [p for p in os.environ.get("NODE_PATH", "").split(os.pathsep) if p]
    paths.append(str(Path(node).resolve().parent.parent / "lib/node_modules"))
    paths.extend(str(manifest.parent.parent) for manifest in cached)
    return node, {
        **os.environ,
        "CATEGORY_PYTHON": sys.executable,
        "NODE_PATH": os.pathsep.join(dict.fromkeys(paths)),
    }


def confirm_saved_run(db):
    # Recheck under the shared site lock in case the checkpoint changed after web startup.
    sys.path.insert(0, str(HERE.parents[1]))
    import demo_resume

    while True:
        state = dict(db.execute("SELECT key,value FROM worker_state"))
        saved = demo_resume.category_checkpoint(HERE, state)
        if demo_resume.source_blocked(db, state) or not demo_resume.category_can_resume(
            saved
        ):
            raise SystemExit(
                "The recorded public category session is no longer eligible to resume"
            )
        if saved["state"] != "backoff":
            return
        wait = datetime.fromisoformat(saved["at"]).timestamp() + 30 - time.time()
        if wait <= 0:
            return
        time.sleep(min(wait, 2))


def store(db, batch, manifest):
    url = batch["collection_url"]
    match = re.fullmatch(re.escape(ROOT) + r"/(?:zh/)?c/([a-z0-9-]+)", url)
    start, end, number = (
        int(batch[k]) for k in ("start_position", "end_position", "page_number")
    )
    cards = batch["cards"]
    if not match or end - start + 1 != len(cards) or start < 1 or number < 1:
        raise ValueError("Invalid observed category range")
    if not cards and (not batch["terminal"] or not batch.get("terminal_evidence")):
        raise ValueError("Missing terminal-page evidence")
    if bool(batch["has_more"]) == bool(batch["terminal"]):
        raise ValueError("The page must show a button or a verified end")
    if (
        start > 1
        and not db.execute(
            "SELECT 1 FROM category_page_captures WHERE collection_url=? AND end_position=?",
            (url, start - 1),
        ).fetchone()
    ):
        raise ValueError("The preceding category batch has not been recorded")
    group, lang = match[1], locale(url)
    stamp = batch["observed_at"]
    validated = []
    for pos, card in enumerate(cards, start):
        page = card["detail_url"]
        sid = source_id(page)
        if (
            sid != card["source_id"]
            or not sid
            or locale(page) != lang
            or card["position"] != pos
        ):
            raise ValueError(f"Invalid observed card at {url}, position {pos}")
        thumb = image_url(card.get("thumbnail_url"))
        original = card.get("original_url")
        if original and not original_url(original, sid):
            raise ValueError(f"Unverified original URL for {sid}")
        validated.append((card, pos, page, sid, thumb, original))
    prior = db.execute(
        "SELECT source_id FROM category_page_cards WHERE collection_url=? AND position BETWEEN ? AND ? ORDER BY position",
        (url, start, end),
    ).fetchall()
    if prior and [x[0] for x in prior] != [v[3] for v in validated]:
        # Previous observations remain in the immutable JSON archive. A changed listing
        # invalidates later offsets until the source browser reaches them again.
        db.execute(
            "DELETE FROM category_page_cards WHERE collection_url=? AND position>=?",
            (url, start),
        )
        db.execute(
            "DELETE FROM category_page_captures WHERE collection_url=? AND start_position>=?",
            (url, start),
        )
        db.execute(
            "DELETE FROM category_page_evidence WHERE collection_url=? AND start_position>=?",
            (url, start),
        )
    if batch["terminal"]:
        db.execute(
            "DELETE FROM category_page_cards WHERE collection_url=? AND position>?",
            (url, end),
        )
        db.execute(
            "DELETE FROM category_page_captures WHERE collection_url=? AND start_position>?",
            (url, max(start, end)),
        )
        db.execute(
            "DELETE FROM category_page_evidence WHERE collection_url=? AND start_position>?",
            (url, max(start, end)),
        )
    for card, pos, page, sid, thumb, original in validated:
        observed, known = (
            bool(original),
            db.execute(
                "SELECT image_url,width,height FROM items WHERE source_id=?", (sid,)
            ).fetchone(),
        )
        if not original and known:
            original = original_url(known[0], sid)
        width, height = card.get("width"), card.get("height")
        if not (
            observed
            and type(width) is int
            and type(height) is int
            and width > 0
            and height > 0
        ):
            width, height = (known[1], known[2]) if known else (None, None)
        zh, en = (page, None) if lang == "zh" else (None, page)
        db.execute(
            """INSERT INTO items(source_id,slug,page_url,zh_url,en_url,title,image_url,thumbnail_url,category,
                   suffix,locale,metadata_state,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET
                   title=coalesce(items.title,excluded.title),image_url=coalesce(items.image_url,excluded.image_url),
                   thumbnail_url=coalesce(items.thumbnail_url,excluded.thumbnail_url),category=coalesce(items.category,excluded.category),
                   zh_url=coalesce(items.zh_url,excluded.zh_url),en_url=coalesce(items.en_url,excluded.en_url),
                   suffix=coalesce(items.suffix,excluded.suffix),locale=coalesce(items.locale,excluded.locale),
                   updated_at=CASE WHEN items.image_url IS NULL AND excluded.image_url IS NOT NULL THEN excluded.updated_at ELSE items.updated_at END,
                   metadata_state=CASE WHEN items.metadata_state='listed' AND excluded.image_url IS NOT NULL THEN 'card' ELSE items.metadata_state END""",
            (
                sid,
                segment(page),
                page,
                zh,
                en,
                card["title"],
                original,
                thumb,
                group,
                Path(original).suffix if original else None,
                lang,
                "card" if original else "listed",
                stamp,
            ),
        )
        db.execute(
            """INSERT INTO category_page_cards VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(collection_url,position)
                    DO UPDATE SET source_id=excluded.source_id,title=excluded.title,thumbnail_url=excluded.thumbnail_url,
                    original_url=coalesce(excluded.original_url,category_page_cards.original_url),width=coalesce(excluded.width,category_page_cards.width),
                    height=coalesce(excluded.height,category_page_cards.height),detail_url=excluded.detail_url,
                    evidence=excluded.evidence,observed_at=excluded.observed_at""",
            (
                url,
                pos,
                sid,
                card["title"],
                thumb,
                original,
                width,
                height,
                page,
                card.get("evidence", "page-card")
                if observed
                else "prior-source"
                if original
                else "thumbnail-only",
                stamp,
            ),
        )
        if width and height:
            db.execute(
                "UPDATE items SET width=coalesce(width,?),height=coalesce(height,?) WHERE source_id=? AND image_url=?",
                (width, height, sid, original),
            )
        db.execute(
            """INSERT INTO memberships VALUES(?,?,'category',?,?) ON CONFLICT(source_id,collection_url)
                    DO UPDATE SET position=(SELECT min(position) FROM category_page_cards WHERE collection_url=excluded.collection_url
                    AND source_id=excluded.source_id)""",
            (sid, url, group, pos),
        )
        if original:
            db.execute(
                "UPDATE pages SET state='covered-card' WHERE source_id=? AND kind='detail' AND state IN ('queued','retry')",
                (sid,),
            )
        else:
            add_page(db, page, "detail", -4, sid)
            db.execute(
                "UPDATE pages SET priority=min(priority,-4) WHERE url=? AND kind='detail' AND state IN ('queued','retry')",
                (page,),
            )
    db.execute(
        """INSERT OR REPLACE INTO category_page_captures VALUES(?,?,?,?,?,?,?,?,?)""",
        (
            url,
            start,
            end,
            number,
            int(batch["has_more"]),
            int(batch["terminal"]),
            stamp,
            batch["heading"],
            manifest,
        ),
    )
    db.execute(
        """INSERT OR REPLACE INTO category_page_evidence
               (collection_url,start_position,source_total,button_visible,basis,receipts) VALUES(?,?,?,?,?,?)""",
        (
            url,
            start,
            batch.get("source_total"),
            int(batch.get("button_visible", batch["has_more"])),
            batch.get("terminal_basis")
            or ("rendered-end" if batch["terminal"] else "rendered-page"),
            json.dumps(batch.get("receipts", []), separators=(",", ":")),
        ),
    )
    return [v[3] for v in validated]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=HERE / "site-inventory.sqlite")
    parser.add_argument("--init", action="store_true")
    parser.add_argument(
        "--enroll-rate",
        action="store_true",
        help="Enroll the current documented category-button 429 for a later ordinary UI check",
    )
    parser.add_argument(
        "--recover-rate",
        action="store_true",
        help="Wait for an already enrolled public category-button check",
    )
    parser.add_argument(
        "--replay-plan",
        action="store_true",
        help="Read saved category page fingerprints without changing the records",
    )
    parser.add_argument("--boost", action="store_true")
    parser.add_argument(
        "--audit",
        action="store_true",
        help="Compare observed Chinese and English material IDs and completed category ranges",
    )
    parser.add_argument(
        "--plan", action="store_true", help="Show persisted public category progress"
    )
    parser.add_argument(
        "--browse",
        action="store_true",
        help="Continue with ordinary browser clicks on public category pages",
    )
    parser.add_argument(
        "--robots",
        action="store_true",
        help="Check the live robots rules against public category routes",
    )
    args = parser.parse_args()
    with sqlite3.connect(args.db, timeout=30) as db:
        db.executescript(SCHEMA)
        if args.init:
            return
        if args.audit:
            print(json.dumps(compare_languages(db), ensure_ascii=False, indent=2))
            return
        if args.robots:
            rules = json.load(sys.stdin)
            robot = urllib.robotparser.RobotFileParser(ROOT + "/robots.txt")
            if "sitemap:" not in rules["text"].lower():
                raise ValueError("Could not verify the source robots rules")
            robot.parse(rules["text"].splitlines())
            if any(
                not robot.can_fetch("Moodisle-Local-Demo-Inventory/1.0", url)
                for url in rules["urls"]
            ):
                raise ValueError(
                    "The source robots rules exclude the requested public category route"
                )
            print(max(8, robot.crawl_delay("Moodisle-Local-Demo-Inventory/1.0") or 0))
            return
        if args.enroll_rate or args.recover_rate:
            import category_rate

            with Path(str(args.db) + ".worker.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise SystemExit(
                        "A source-site worker already owns the metadata lock"
                    )
                if args.enroll_rate:
                    print(json.dumps(category_rate.enroll(), ensure_ascii=False))
                    return
                node, env = browser_runtime()
                raise SystemExit(category_rate.recover(db, node, env, lock))
        if args.plan or args.replay_plan:
            data = {}
            for url, n, end, terminal in db.execute(
                "SELECT collection_url,page_number,end_position,terminal FROM category_page_captures ORDER BY collection_url,page_number"
            ):
                data[url] = {"page": n, "positions": end, "terminal": bool(terminal)}
                hold = ARCHIVE / locale(url) / segment(url) / "repeated-page.json"
                if hold.exists():
                    data[url]["unresolved_repetition"] = True
            if args.replay_plan:
                for url, num, start, end in db.execute(
                    "SELECT collection_url,page_number,start_position,end_position FROM category_page_captures"
                ):
                    keys = [
                        r[0]
                        for r in db.execute(
                            "SELECT source_id FROM category_page_cards WHERE collection_url=? AND position BETWEEN ? AND ? ORDER BY position",
                            (url, start, end),
                        )
                    ]
                    data[url].setdefault("batches", {})[num] = [
                        start,
                        end,
                        hashlib.sha256(" ".join(keys).encode()).hexdigest(),
                    ]
            print(json.dumps(data))
            return
        if args.browse:
            if args.db != HERE / "site-inventory.sqlite":
                raise ValueError(
                    "Browser capture uses the existing local demonstration inventory"
                )
            with Path(str(args.db) + ".worker.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise SystemExit(
                        "A source-site worker already owns the metadata lock"
                    )
                if db.execute(
                    "SELECT value FROM worker_state WHERE key='pause' AND value!=''"
                ).fetchone():
                    raise SystemExit("The source site has an unresolved service pause")
                status_file = HERE / "category-capture-state.json"
                if status_file.exists():
                    previous = json.loads(status_file.read_text())
                    if re.search(
                        r"HTTP (401|403|429)|verification required",
                        previous.get("reason", ""),
                        re.IGNORECASE,
                    ):
                        raise SystemExit(
                            "The source category browser has a recorded access refusal"
                        )
                if os.environ.get("CATEGORY_RESUME") == "1":
                    confirm_saved_run(db)
                node, env = browser_runtime()
                result = subprocess.run(
                    [node, str(HERE / "capture_categories.cjs")],
                    check=False,
                    env=env,
                    pass_fds=(lock.fileno(),),
                )
                raise SystemExit(result.returncode)
        batch = json.load(sys.stdin)
        content = json.dumps(batch, ensure_ascii=False, separators=(",", ":"))
        digest = hashlib.sha256(content.encode()).hexdigest()[:16]
        folder = (
            ARCHIVE / locale(batch["collection_url"]) / segment(batch["collection_url"])
        )
        if not re.fullmatch(r"[a-z0-9-]+", folder.name):
            raise ValueError("Invalid collection key")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{int(batch['page_number']):05d}-{digest}.json"
        with db:
            keys = store(db, batch, str(path.relative_to(HERE)))
            sequence = audit_sequence(db, batch)
            if not path.exists():
                temp = path.with_suffix(".tmp")
                temp.write_text(content, encoding="utf8")
                temp.replace(path)
        if sequence:
            with (folder / "sequence-observations.ndjson").open(
                "a", encoding="utf8"
            ) as log:
                log.write(json.dumps(sequence, separators=(",", ":")) + "\n")
            if sequence["hold"]:
                marker = folder / "repeated-page.json"
                marker.write_text(json.dumps(sequence), encoding="utf8")
    if args.boost and keys:
        from media_sync import prioritize

        prioritize(keys)
    if sequence and sequence["hold"]:
        raise SystemExit(
            "The last three public batches had identical ordered IDs; this category remains unverified."
        )


if __name__ == "__main__":
    main()
