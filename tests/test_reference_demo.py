"""Catalog integration checks for incremental demo media and existing detail slugs."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import reference_demo as demo


def item(slug, **attrs):
    return {"id": slug, "title": slug, "src": "/assets/" + slug + ".webp", **attrs}


class DemoCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "catalog.sqlite3"

    def test_missing_db_changes_nothing(self):
        original = [item("local")]
        self.assertEqual(demo.merge(original, self.db), original)
        self.assertIsNone(demo.find(self.db, "local"))
        self.assertEqual(demo.browse(self.db)["total"], 0)
        self.assertIsNone(demo.marker(self.db))
        self.assertFalse(self.db.exists())

    def test_replay_identity_and_bilingual_pagination(self):
        records = [item("tea", reference_id="original01", kind="photo", category="life",
                        reference_url="https://example.test/zh/meme/original01-cup-of-tea",
                        title="喝一杯咖啡", title_en="An Espresso", tags=["咖啡"],
                        demo_collections=["drinks", "life"], tags_en=["Coffee"]),
                   item("still-life", kind="artwork", category="life", tags=["咖啡"])]
        self.assertEqual(demo.ingest(self.db, records)["inserted"], 2)
        v = demo.marker(self.db)
        self.assertEqual(demo.ingest(self.db, records)["unchanged"], 2)
        self.assertEqual(demo.marker(self.db), v)
        for alias in ("original01", "original01-cup-of-tea", "tea"):
            self.assertEqual(demo.find(self.db, alias)["id"], "tea")
        for text in ("一杯", "杯咖啡", "An ESPRESSO", "eSp"):
            self.assertEqual(demo.browse(self.db, q=text, kind="photo", category="life",
                                         collection="life", tag="coffee")["total"], 1)
        self.assertEqual(demo.browse(self.db, q='x" OR "y')["total"], 0)
        page = demo.browse(self.db, tag="咖啡", offset=1, limit=1)
        self.assertEqual((page["total"], page["items"][0]["id"]), (2, "still-life"))
        self.assertEqual(demo.browse(self.db, tag="咖啡", offset=4)["items"], [])
        self.assertEqual(demo.ingest(self.db, [dict(records[0], title="清晨咖啡")])["updated"], 1)
        self.assertNotEqual(demo.marker(self.db), v)
        self.assertEqual(demo.browse(self.db, q="清晨咖啡")["total"], 1)

    def test_merged_rows_keep_all_slugs_terms_and_verified_metadata(self):
        sha1, sha2 = "a" * 64, "b" * 64
        first = item("first", asset_sha256=sha1, reference_id="original01", tags=["旧"],
                     reference_match="identical-bytes", author="Museum", demo_collections=["one"])
        second = item("second", asset_sha256=sha2, tags=["Two"], demo_collections=["two"])
        demo.ingest(self.db, [first, second])
        bridge = item("new-slug", reference_id="original01", asset_sha256=sha2, reference_collection="three")
        stats = demo.ingest(self.db, [bridge])
        self.assertEqual(stats["merged"], 1)
        for alias in ("first", "second", "new-slug", "original01"):
            self.assertEqual(demo.find(self.db, alias)["id"], "first")
        self.assertEqual(demo.find(self.db, "second")["author"], "Museum")
        self.assertEqual(demo.browse(self.db)["total"], 1)
        for collection in ("one", "two", "three"):
            self.assertEqual(demo.browse(self.db, collection=collection)["total"], 1)
        base = [item("base-art", asset_sha256=sha1, title="Original name"),
                item("local-only")]
        merged = demo.merge(base, self.db)
        self.assertEqual([r["id"] for r in merged], ["base-art", "local-only"])
        self.assertEqual(merged[0]["title"], "Original name")
        self.assertTrue({"first", "second", "new-slug", "original01"}.issubset(merged[0]["aliases"]))

    def test_exact_asset_proof_stays_with_its_file_and_license(self):
        official = item("verified", reference_id="shared", asset_sha256="c" * 64,
                        reference_match="identical-bytes", license="CC0", commercial=True,
                        reference_positions={"art": 2}, demo_collections=["art"])
        demo.ingest(self.db, [official])
        base = item("legacy-caption", reference_id="shared", src="/assets/placeholder.png")
        merged = demo.merge([base], self.db)[0]
        self.assertEqual((merged["id"], merged["src"], merged["license"]),
                         ("legacy-caption", official["src"], "CC0"))
        restricted = dict(official, id="local-only-copy", local_demo_only=True, commercial=False,
                          src="/assets/demo/copy.png", license="local demo", reference_positions={"recent": 5})
        demo.ingest(self.db, [restricted])
        effective = demo.find(self.db, "local-only-copy")
        self.assertEqual((effective["src"], effective["license"]), (official["src"], "CC0"))
        self.assertNotIn("local_demo_only", effective)
        self.assertEqual(effective["reference_positions"], {"art": 2, "recent": 5})

    def test_original_png_replaces_matching_pixels_without_changing_public_slug(self):
        official = item("existing-sticker", reference_id="published", license="CC BY 4.0",
                        reference_match="identical-pixels", asset_sha256="a"*64, reference_sha256="b"*64)
        original = dict(official, id="published", src="/assets/downloaded.png", asset_sha256="b"*64,
                        reference_match="identical-bytes")
        demo.ingest(self.db, [original,official])
        for effective in (demo.find(self.db,"published"),demo.merge([official],self.db)[0]):
            self.assertEqual((effective["src"],effective["reference_match"],effective["license"]),
                             (original["src"],"identical-bytes","CC BY 4.0"))
        self.assertEqual(demo.merge([official],self.db)[0]["id"],"existing-sticker")

    def test_manifest_validates_files_and_rolls_back(self):
        images = self.root / "assets"
        images.mkdir()
        content = b"local downloaded content"
        (images / "one.webp").write_bytes(content)
        manifest = self.root / "items.jsonl"
        valid = item("one")
        manifest.write_text(json.dumps(valid) + "\n" + json.dumps(item("missing")))
        with self.assertRaises(ValueError):
            demo.ingest_manifest(self.db, manifest, self.root)
        self.assertEqual(demo.browse(self.db)["total"], 0)
        manifest.write_text(json.dumps(valid))
        demo.ingest_manifest(self.db, manifest, self.root)
        self.assertEqual(demo.find(self.db, "one")["asset_sha256"], hashlib.sha256(content).hexdigest())
        rev = demo.marker(self.db)
        for src in ("/assets/../elsewhere.jpg", "/media/private.png", "https://example.test/a"):
            with self.assertRaises(ValueError):
                demo.ingest(self.db, [item("valid"), item("invalid", src=src)])
        self.assertEqual(demo.marker(self.db), rev)
        self.assertIsNone(demo.find(self.db, "valid"))


if __name__ == "__main__":
    unittest.main()
