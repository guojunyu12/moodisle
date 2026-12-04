"""Import public detail links and positions recorded after using a category's Load more button."""

import argparse
import json
import re
import sqlite3
from pathlib import Path

from inventory import HERE, ROOT, SCHEMA, add_page, image_url, segment, source_id


def import_order(db, captures):
    keys = []
    for listing in captures:
        collection = listing["url"]
        match = re.fullmatch(re.escape(ROOT) + r"/zh/c/([a-z0-9-]+)", collection)
        if not match or listing["state"] != "loaded":
            raise ValueError(f"Invalid category observation: {collection}")
        group = match.group(1)
        seen = set()
        for number, card in enumerate(listing["cards"], listing["initial_count"] + 1):
            page = card["href"]
            key = source_id(page)
            if (
                not key
                or not page.startswith(ROOT + "/zh/meme/")
                or number != card["position"]
                or key in seen
            ):
                raise ValueError(f"Invalid category card: {collection}, {card}")
            seen.add(key)
            keys.append(key)
            db.execute(
                """INSERT INTO items(source_id,slug,page_url,zh_url,title,thumbnail_url,category,locale)
                   VALUES(?,?,?,?,?,?,?,'zh') ON CONFLICT(source_id) DO UPDATE SET
                   zh_url=coalesce(items.zh_url,excluded.zh_url),title=coalesce(items.title,excluded.title),
                   thumbnail_url=coalesce(items.thumbnail_url,excluded.thumbnail_url),
                   category=coalesce(items.category,excluded.category)""",
                (
                    key,
                    segment(page),
                    page,
                    page,
                    card["title"],
                    image_url(card.get("thumbnail")),
                    group,
                ),
            )
            db.execute(
                """INSERT INTO memberships VALUES(?,?,'category',?,?) ON CONFLICT(source_id,collection_url)
                   DO UPDATE SET position=excluded.position""",
                (key, collection, group, number),
            )
            if not db.execute(
                "SELECT image_url FROM items WHERE source_id=?", (key,)
            ).fetchone()[0]:
                add_page(db, page, "detail", -3, key)
                db.execute(
                    """UPDATE pages SET priority=min(priority,-3) WHERE url=? AND kind='detail'
                       AND state IN ('queued','retry')""",
                    (page,),
                )
    return list(dict.fromkeys(keys))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "manifest",
        type=Path,
        nargs="?",
        default=HERE / "visible/category-second-page.json",
    )
    parser.add_argument("--db", type=Path, default=HERE / "site-inventory.sqlite")
    parser.add_argument(
        "--boost-media",
        action="store_true",
        help="Prioritize these cards in the local media queue",
    )
    args = parser.parse_args()
    captures = json.loads(args.manifest.read_text(encoding="utf-8"))
    with sqlite3.connect(args.db, timeout=30) as db:
        db.executescript(SCHEMA)
        with db:
            keys = import_order(db, captures)
    result = {
        "categories": len(captures),
        "positions": sum(len(r["cards"]) for r in captures),
        "distinct": len(keys),
    }
    if args.boost_media:
        from media_sync import prioritize

        result["prioritized_pending"] = sum(
            prioritize(keys[k : k + 120]) for k in range(0, len(keys), 120)
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
