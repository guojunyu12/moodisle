"""Homepage previews keep full-library counts without downloading the whole index."""
from collections import Counter
import json
import unittest
from unittest.mock import patch

import studio


class HomeCatalogTests(unittest.TestCase):
    def test_topics_keep_their_covers_and_full_counts(self):
        with patch.dict('os.environ', MOODISLE_LOCAL_DEMO='0'):
            version = studio.catalog_version()
            rows = studio.browsing_index(version)['items']
            summary = studio.home_catalog(version)

        covers = {row['id']: row for row in summary['items']}
        self.assertLess(len(json.dumps(summary).encode()), len(json.dumps(rows).encode()) // 5)
        self.assertEqual(summary['category_counts'], Counter(row['category'] for row in rows))
        self.assertEqual(summary['collection_counts'], Counter(row['source_collection'] for row in rows if row.get('source_collection')))
        for lang, topics in summary['topics'].items():
            def tags(row):
                return (row.get('tags_en') if lang == 'en' else None) or row['tags']
            for topic in topics:
                self.assertIn(topic['tag'], tags(covers[topic['id']]))
                self.assertEqual(topic['count'], sum(topic['tag'] in tags(row) for row in rows))
