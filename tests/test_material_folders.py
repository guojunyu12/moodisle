"""Private folder membership and article candidate boundaries through browser-session endpoints."""
import json
import unittest
from unittest.mock import patch

import server
import storage
from test_web import WebFlowFixture


class MaterialFolderTests(WebFlowFixture, unittest.TestCase):
    def setUp(self):
        self.cookie, self.user = self.register(self._testMethodName + '@example.test')
        prototype = server.studio.public_item('roger-pigeon')
        self.images = {
            key: dict(prototype, id=key, title='开心庆祝', commercial=key != 'personal',
                      tags=['开心', '庆祝'], src='/assets/' + key + '.png')
            for key in ('first', 'second', 'personal', 'outside')
        }
        for mock in (patch.object(server.studio, 'public_item', side_effect=self.images.get),
                     patch.object(server.studio, 'catalog', return_value=list(self.images.values())),
                     patch.object(server.studio, 'matching_model', return_value=('https://example.test','test','key'))):
            mock.start()
            self.addCleanup(mock.stop)
        for key in self.images:
            self.call('POST', '/api/favorites', {'id': key})
        self.folder = self.call('POST', '/api/folders', {'name': '工作日'})
        self.path = '/api/folders/' + self.folder['id']

    def call(self, method, path, data=None, status=200, cookie=None, key=None):
        response, _, body = self.req(method, path, data, self.cookie if cookie is None else cookie,
                                     {'Idempotency-Key':key} if key else None)
        self.assertEqual(response, status, body)
        return body

    def match(self, key, status=200, **options):
        return self.call('POST', '/api/v1/match', dict(article='周末开心庆祝啦！', count=1,
                         folder_id=self.folder['id'], **options), key=key, status=status)

    def test_create_and_file_retries_rollback_and_account_switch(self):
        url = '/api/folders'
        create = {'name': '新夹', 'item': 'first'}
        created = self.call('POST', url, create)
        self.assertEqual(self.call('POST', url, create), created)
        self.call('POST', url, dict(create, item='second'), status=409)
        self.call('POST', url, {'name': '应回滚', 'item': 'work-private'}, status=400)
        found = self.call('GET', url + '?item=first')['items']
        self.assertEqual({f['name']: (f['count'], f['contains_item']) for f in found},
                         {'新夹': (1, True), '工作日': (0, False)})
        other, _ = self.register('quick-file-other@example.test')
        for method, path, body in [('GET', url, None), ('POST', url, create),
                                   ('POST', self.path + '/items', {'id': 'first'})]:
            result = self.req(method, path, body, other, {'X-Moodisle-Folder-Owner': str(self.user['id'])})
            self.assertEqual(result[0], 409)
        self.assertEqual(self.call('GET', url, cookie=other)['items'], [])

    def test_switching_accounts_does_not_change_the_other_accounts_favorites(self):
        other, other_user = self.register('other-favorite-owner@example.test')
        current = {'X-Moodisle-Favorite-Owner': str(other_user['id'])}
        stale = {'X-Moodisle-Favorite-Owner': str(self.user['id'])}
        self.assertEqual(self.req('POST', '/api/favorites', {'id': 'first'}, other, current)[0], 200)
        self.assertEqual(self.req('POST', '/api/favorites', {'id': 'second'}, other, stale)[0], 409)
        self.assertEqual(self.req('DELETE', '/api/favorites/first', cookie=other, headers=stale)[0], 409)
        saved = self.call('GET', '/api/favorites', cookie=other)['items']
        self.assertEqual([item['id'] for item in saved], ['first'])
        self.assertEqual(self.req('DELETE', '/api/favorites/first', cookie=other, headers=current)[0], 200)
        self.assertEqual(self.call('GET', '/api/favorites', cookie=other)['items'], [])

    def test_private_folder_crud_and_favorite_cascade(self):
        other, _ = self.register('different-folder-owner@example.test')
        second = self.call('POST', '/api/folders', {'name': '周末'})
        self.call('POST', '/api/folders', {'name': '工作日'}, status=409)
        self.call('POST', self.path, {'name':' '}, status=400)
        self.call('POST', self.path, {'name':'工作'})
        self.assertEqual(self.call('GET', self.path)['name'], '工作')
        for method, suffix, body in [('GET','',None),('POST','',{'name':'foreign'}),('DELETE','',None),
                                     ('POST','/items',{'id':'first'}),('DELETE','/items/first',None)]:
            self.call(method,self.path+suffix,body,status=404,cookie=other)
            self.assertEqual(self.req(method,self.path+suffix,body)[0],401)
        self.assertEqual(self.call('GET','/api/folders',cookie=other)['items'], [])
        self.call('POST','/api/v1/match',{'folder_id':self.folder['id'],'article':'开心庆祝！'},cookie=other,status=404)
        for _ in range(2):
            self.call('POST', self.path+'/items', {'id':'first'})
        self.call('POST', '/api/folders/'+second['id']+'/items', {'id':'first'})
        self.call('POST', self.path+'/items', {'id':'personal'})
        self.call('POST', self.path+'/items', {'id':'work-private'}, status=400)
        counts = {f['name']:(f['count'],f['commercial_count']) for f in self.call('GET','/api/folders')['items']}
        self.assertEqual(counts, {'工作':(2,1),'周末':(1,1)})
        self.call('DELETE','/api/favorites/first')
        self.assertEqual([i['id'] for i in self.call('GET',self.path)['items']], ['personal'])
        self.assertEqual(self.call('GET','/api/folders/'+second['id'])['items'], [])
        self.call('POST', self.path+'/items', {'id':'first'},status=400)
        self.call('DELETE', self.path)
        self.assertIn('personal', [i['id'] for i in self.call('GET','/api/favorites')['items']])

    def test_ai_candidate_menu_local_matching_and_history_edits(self):
        for key in ('first','second','personal'):
            self.call('POST',self.path+'/items',{'id':key})
        response = {'choices':[{'message':{'content':json.dumps({'placements':[
            {'line':0,'id':'outside'}, {'line':0,'id':'personal'}, {'line':0,'id':'first'}]})}}]}
        with patch.object(server.studio, 'request_model', return_value=response) as model:
            result = self.match('folder-ai', commercial=True)
            menu = json.loads(json.loads(model.call_args.args[1])['messages'][1]['content'])['catalog']
            self.assertEqual({i['id'] for i in menu}, {'first','second'})
        history = '/api/matches/' + result['id']
        self.assertEqual(result['placements'][0]['image']['id'],'first')
        self.assertEqual(set(result['placements'][0]['candidate_ids']), {'first','second'})
        edit = {'revision':1,'paragraph':0,'action':'replace'}
        replaced = self.call('POST',history+'/edit',edit)
        self.assertEqual(replaced['placements'][0]['image']['id'],'second')
        self.call('DELETE',self.path+'/items/first')
        self.assertFalse(self.call('GET',history)['placements'][0]['can_replace'])
        self.call('POST',history+'/edit',dict(edit,revision=2),status=409)
        local = self.match('folder-local', mode='local', commercial=True)
        self.assertEqual([p['image']['id'] for p in local['placements']], ['second'])
        self.call('DELETE',self.path)
        replay = self.match('folder-ai', commercial=True)
        self.assertEqual(replay['revision'],2)
        self.assertFalse(replay['placements'][0]['can_replace'])
        self.assertEqual(self.call('GET',history)['markdown'],replaced['markdown'])

    def test_empty_filtered_and_mid_request_change_do_not_spend(self):
        self.match('empty',status=422)
        self.call('POST',self.path+'/items',{'id':'personal'})
        with patch.object(server.studio, 'request_model') as model:
            self.match('no-commercial',status=422,commercial=True)
            self.match('local-empty',status=422,commercial=True,mode='local')
            model.assert_not_called()
        self.call('POST',self.path+'/items',{'id':'first'})
        def remove_during_model(*args, **kwargs):
            with storage.connect() as db:
                db.execute('DELETE FROM favorites WHERE uid=? AND item=?',(self.user['id'],'first'))
            return {'choices':[{'message':{'content':'{"placements":[{"line":0,"id":"first"}]}'}}]}
        with patch.object(server.studio,'request_model',side_effect=remove_during_model):
            self.match('concurrent-removal',status=409,commercial=True)
        me = self.call('GET','/api/me')
        self.assertEqual((me['article_match_quota']['remaining'],me['user']['credits']), (3,self.user['credits']))
        self.assertEqual(self.call('GET','/api/matches')['total'],0)
