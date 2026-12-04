"""Browser session contracts for saved illustrations and account-scoped edits."""
import json
import unittest
from unittest.mock import patch

import server
import storage
from test_web import WebFlowFixture


class ArticleHistoryTests(WebFlowFixture, unittest.TestCase):
    article = '# Original\r\n\r\n开心庆祝工作终于完成。\r\n\r\n下班快乐，今天开心回家！'
    body = {'article': article, 'count': 2, 'commercial': True}
    key = {'Idempotency-Key': 'my:job-1'}

    def setUp(self):
        self.cookie, self.user = self.register(self._testMethodName + '@example.test')
        prototype = server.studio.public_item('roger-pigeon')
        self.images = [
            dict(prototype, id=f'candidate-{n}', title='开心'+str(n), src=f'/assets/c-{n}.png',
                 credit=f'Credit {n}', attribution_required=True, commercial=(n != 4))
            for n in range(5)
        ]
        catalog = patch.object(server.studio, 'catalog', return_value=self.images)
        config = patch.object(server.studio, 'matching_model', return_value=('https://example.test','test','fixture'))
        choices = [{'line':line,'id':self.images[i]['id'], 'reason':'Initial selection'} for i,line in enumerate([2,4])]
        transport = patch.object(server.studio, 'request_model', return_value={
            'choices':[{'message':{'content':json.dumps({'placements':choices})}}]})
        self.model = transport.start()
        self.addCleanup(transport.stop)
        for fixture in (catalog, config):
            fixture.start()
            self.addCleanup(fixture.stop)

    def test_account_history_edit_without_charge_and_content_deletion(self):
        status, _, saved = self.req('POST','/api/v1/match',self.body,self.cookie,self.key)
        self.assertEqual(status, 200, saved)
        path = '/api/matches/' + saved['id']
        self.assertEqual(saved['article'], self.article)
        self.assertTrue(all(p['can_replace'] for p in saved['placements']))
        other, _ = self.register('other-article-owner@example.test')
        for method, suffix, body in (('GET','',None),('DELETE','',None),('POST','/edit',{'revision':1,'paragraph':2,'action':'remove'})):
            self.assertEqual(self.req(method,path+suffix,body,other)[0],404)
            self.assertEqual(self.req(method,path+suffix,body)[0],401)
        self.assertEqual(self.req('GET','/api/matches',cookie=other)[2]['total'],0)
        entries=self.req('GET','/api/matches?limit=1',cookie=self.cookie)[2]
        self.assertEqual((entries['total'], entries['items'][0]['title'], entries['items'][0]['count']),(1,'Original',2))
        self.assertEqual(self.req('GET','/api/matches?offset=1',cookie=self.cookie)[2]['items'],[])
        def edit(revision, action):
            return self.req('POST',path+'/edit',{'revision':revision,'paragraph':2,'action':action},self.cookie)
        status,_,changed=edit(1,'replace')
        self.assertEqual(status,200,changed)
        self.assertEqual(changed['revision'],2)
        new_id=changed['placements'][0]['image']['id']
        self.assertNotIn(new_id,['candidate-0','candidate-1','candidate-4'])
        self.assertNotIn('reason',changed['placements'][0])
        self.assertIn('Credit '+new_id[-1],changed['markdown'])
        self.assertNotIn('Credit 0',changed['markdown'])
        self.assertEqual(edit(1,'remove')[0],409)
        self.assertEqual(self.req('GET',path,cookie=self.cookie)[2]['markdown'],changed['markdown'])
        status,_,cut=edit(2,'remove')
        self.assertEqual(status,200,cut)
        self.assertEqual([p['paragraph'] for p in cut['placements']],[4])
        self.assertEqual(cut['article'],self.article)
        self.assertEqual(self.req('DELETE',path,cookie=self.cookie)[0],200)
        self.assertEqual(self.req('GET',path,cookie=self.cookie)[0],404)
        self.assertEqual(self.req('GET','/api/matches',cookie=self.cookie)[2]['total'],0)
        self.assertEqual(self.req('POST','/api/v1/match',self.body,self.cookie,self.key)[0],404)
        me=self.req('GET','/api/me',cookie=self.cookie)[2]
        self.assertEqual((me['article_match_quota']['remaining'],me['user']['credits']),(2,self.user['credits']))
        self.model.assert_called_once()
        with storage.connect() as db:
            row=db.execute('SELECT result FROM jobs WHERE uid=? AND request_id=?',(self.user['id'],'my:job-1')).fetchone()
            self.assertEqual(json.loads(row['result']),{'deleted':True})

    def test_legacy_matches_restore_original_and_preserve_unrecoverable_export(self):
        saved=self.req('POST','/api/v1/match',self.body,self.cookie,self.key)[2]
        old={key:saved[key] for key in ('mode','markdown','placements','credits')}
        old['placements']=[{k:v for k,v in p.items() if k not in ('candidate_ids','can_replace')} for p in old['placements']]
        def store_old(result):
            with storage.connect() as db:
                db.execute('UPDATE jobs SET result=? WHERE uid=? AND request_id=?',
                           (json.dumps(result),self.user['id'],'my:job-1'))
        store_old(old)
        path='/api/matches/'+saved['id']
        status,_,restored=self.req('GET',path,cookie=self.cookie)
        self.assertEqual(status,200)
        self.assertTrue(restored['editable'])
        self.assertEqual(restored['article'],self.article)
        self.assertEqual(self.req('POST','/api/v1/match',self.body,self.cookie,self.key)[2]['id'],saved['id'])
        old['markdown'] = server.studio.markdown(self.article, old['placements'], 'https://former.example.test/old-path')
        store_old(old)
        self.assertEqual(self.req('GET',path,cookie=self.cookie)[2]['article'],self.article)
        old['markdown']='Old nonstandard exported text'
        store_old(old)
        _,_,readonly=self.req('GET',path,cookie=self.cookie)
        self.assertIsNone(readonly['article'])
        self.assertFalse(readonly['editable'])
        self.assertEqual(readonly['markdown'],old['markdown'])
        self.assertEqual(self.req('POST',path+'/edit',{'action':'remove','revision':1,'paragraph':2},self.cookie)[0],409)
        self.assertEqual(self.req('DELETE',path,cookie=self.cookie)[0],200)
        self.model.assert_called_once()
