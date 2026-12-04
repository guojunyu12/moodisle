"""Checks for common chat searches against the public website catalog."""
import hashlib
import unittest
from urllib.parse import urlencode
from unittest.mock import patch

import studio
from PIL import Image
from test_web import WebFlowFixture


class CatalogSearchTests(WebFlowFixture, unittest.TestCase):
    def search(self, query, **params):
        query_string = urlencode({'q': query, 'preview': '1', 'limit': 5, **params})
        with patch.dict('os.environ', MOODISLE_LOCAL_DEMO='0'):
            status, _, result = self.req('GET', '/api/v1/search?' + query_string)
        self.assertEqual(status, 200, result)
        return result

    def test_chat_phrases_and_characters_surface_suitable_reactions(self):
        # Each phrase has at least one known suitable reply in the first five.
        # Ordering can evolve as new assets arrive.
        examples = {
            '谢谢老板！': 'volpeon-blobfox-blobfoxsignthx',
            '打工人': 'blob-worker',
            '终于下班了': 'clockout-cat',
            '开会时的我': 'afternoon-slump',
            '收到啦': 'roger-pigeon',
            '笑死我了': 'fluent-1f602',
            '吃瓜群众': 'snack-otter',
            '划水': 'peek-cat',
            '晚安啦': 'blob-night',
            '早上好': 'sunny-bird',
            '好困': 'fluent-1f971',
            '好累': 'blob-weary',
            '抱一个': 'miss-otter',
            '辛苦了': 'bravo-duck',
            '好耶': 'yes-frog',
            '无语了': 'fluent-1f611',
            '加油呀': 'volpeon-blobfox-blobfoxcheer',
            '破防了': 'fluent-1f62d',
            '点个赞': 'blob-thumbsup',
            '鲸鱼娘表情包': 'whale-mx1951-01',
        }
        for phrase, good_reply in examples.items():
            with self.subTest(phrase=phrase):
                rows = self.search(phrase)['items']
                self.assertIn(good_reply, [row['id'] for row in rows])
        thanks = self.search('谢谢老板')['items']
        self.assertTrue(all(row['kind'] != 'artwork' for row in thanks))

    def test_named_characters_require_a_whole_name_and_can_be_added_later(self):
        owl = {'title': '女子与猫头鹰', 'tags': ['猫头鹰', '艺术'], 'kind': 'artwork', 'width': 100, 'height': 100}
        panda = {'title': '熊猫', 'tags': ['熊猫', '头'], 'kind': 'emoji', 'width': 100, 'height': 100}
        character = {'title': '熊猫头点头', 'tags': ['熊猫头', '同意'], 'kind': 'meme'}
        with patch.object(studio, 'catalog', return_value=[panda, owl]):
            for phrase in ('熊猫头', '熊猫头表情包', '皮卡丘', '已读乱回'):
                with self.subTest(phrase=phrase):
                    self.assertEqual(self.search(phrase)['total'], 0)
        self.assertGreater(studio.search_relevance('熊猫头表情包', character), 0)
        self.assertEqual(studio.search_relevance('熊猫头 生气', character), 0)

    def test_joined_names_and_spoken_queries_match_known_replies(self):
        for spoken, plain in [('软糖狐生气', '软糖狐 生气'), ('软团兔难过', '软团兔 难过'),
                              ('今天辛苦了', '辛苦了'), ('我先下班了', '下班')]:
            with self.subTest(query=spoken):
                found = self.search(spoken, limit=250)
                expected = self.search(plain, limit=250)
                self.assertGreater(found['total'], 0)
                self.assertEqual(found['total'], expected['total'])
                self.assertEqual({row['id'] for row in found['items']}, {row['id'] for row in expected['items']})
                self.assertNotIn('suggestions', found)

    def test_literal_title_wins_over_separate_matching_tags(self):
        as_tags = {'title': '软糖狐', 'tags': ['生气']}
        literal = {'title': '软糖狐生气', 'tags': []}
        spoken = {'title': '我先下班了', 'tags': []}
        self.assertGreater(studio.search_relevance('软糖狐生气', literal), studio.search_relevance('软糖狐生气', as_tags))
        self.assertGreater(studio.search_relevance('我先下班了', spoken), studio.search_relevance('我先下班了', {'title': '下班'}))

    def test_suggestions_count_only_matches_within_the_current_filters(self):
        role = {'id': 'fox', 'title': '软糖狐', 'tags': ['软糖狐'], 'kind': 'gif', 'width': 256, 'height': 256,
                'commercial': True, 'attribution_required': False}
        mood = {**role, 'id': 'angry', 'title': '生气', 'tags': ['生气'], 'kind': 'meme', 'commercial': False}
        credited = {**role, 'id': 'credited', 'attribution_required': True}
        with patch.object(studio, 'catalog', return_value=[role, mood, credited]):
            for filters, counts in [({}, {'软糖狐': 2, '生气': 1}), ({'kind': 'gif'}, {'软糖狐': 2}),
                                    ({'commercial': 1, 'no_credit': 1}, {'软糖狐': 1}), ({'min_size': 512}, {})]:
                with self.subTest(filters=filters):
                    result = self.search('软糖狐生气', **filters)
                    self.assertEqual(result['total'], 0)
                    self.assertEqual([{'query': k, 'total': v} for k, v in counts.items()], result.get('suggestions', []))
                    for suggestion in result.get('suggestions', []):
                        self.assertEqual(self.search(suggestion['query'], **filters)['total'], suggestion['total'])
            self.assertNotIn('suggestions', self.search('软糖狐生气', offset=5))
            for query in ('我不想下班', '软糖狐不生气', '软糖狐 不开心', '软糖狐 绝对虚构词'):
                with self.subTest(query=query):
                    result = self.search(query)
                    self.assertEqual(result['total'], 0)
                    self.assertNotIn('suggestions', result)

    def test_original_chinese_reactions_have_publishable_images(self):
        originals = {
            '熊猫头': 'moodisle-panda-who-me',
            '已读乱回': 'moodisle-read-random-reply',
            '谢谢老板': 'moodisle-thanks-boss',
        }
        for term, expected in originals.items():
            with self.subTest(term=term):
                results = {item['id']: item for item in self.search(term)['items']}
                self.assertIn(expected, results)
                item = results[expected]
                self.assertFalse(item.get('local_demo_only'))
                self.assertEqual((item['kind'], item['author'], item['license']),
                                 ('meme', 'Moodisle Studio', 'Moodisle Original'))
                file = studio.PUBLIC / item['src'].lstrip('/')
                self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), item['asset_sha256'])
                with Image.open(file) as image:
                    self.assertEqual(image.size, (item['width'], item['height']))

    def test_search_requires_each_concept_and_preserves_filters(self):
        sleeping_cat = {'title': '午觉时间', 'tags': ['猫咪', '睡觉']}
        self.assertGreater(studio.search_relevance('猫咪在睡觉', sleeping_cat), 0)
        self.assertEqual(studio.search_relevance('猫咪在开会', sleeping_cat), 0)
        result = self.search('谢谢老板', kind='gif', commercial=1)
        self.assertGreater(result['total'], 0)
        self.assertTrue(all(row['kind'] == 'gif' and row['commercial'] for row in result['items']))
