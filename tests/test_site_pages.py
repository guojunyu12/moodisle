"""Verify public crawler responses, native share previews, and private-route isolation."""
import http.client
import os
import threading
import unittest
from contextlib import closing
from html.parser import HTMLParser
from unittest.mock import patch
from xml.etree import ElementTree
from urllib.parse import urlsplit

import server
import site_pages


class Head(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.lang, self.canonical = '', ''
        self.fields = {}
        self.feed(body.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'html':
            self.lang = attrs['lang']
        if tag == 'meta':
            key = attrs.get('name') or attrs.get('property')
            if key:
                self.fields[key] = attrs.get('content')
        if tag == 'link' and attrs.get('rel') == 'canonical':
            self.canonical = attrs['href']


class SitePagesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(('127.0.0.1',0), server.Web)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,daemon=True)
        cls.thread.start()
        cls.origin = 'http://127.0.0.1:' + str(cls.httpd.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.thread.join()
        cls.httpd.server_close()

    def fetch(self, path, method='GET'):
        with closing(http.client.HTTPConnection('127.0.0.1',self.httpd.server_port,timeout=5)) as conn:
            conn.request(method,path)
            response = conn.getresponse()
            return response.status, response.getheader('Content-Type'), response.read()

    def test_direct_entry_and_share_preview(self):
        with patch.dict(os.environ, {'MOODISLE_PUBLIC_URL':''}):
            for prefix,lang,canonical,title in [('', 'en', '', 'Clocking out'),('/en', 'en', '', 'Clocking out'),
                                                ('/zh','zh-CN','/zh','准时下班')]:
                status,_,body = self.fetch(prefix+'/meme/clockout-cat?via=share')
                self.assertEqual(status,200)
                head = Head(body)
                self.assertEqual(head.lang,lang)
                self.assertEqual(head.canonical,self.origin+canonical+'/meme/clockout-cat')
                self.assertEqual(head.fields['og:title'],title)
                self.assertEqual(head.fields['description'],head.fields['og:description'])
                self.assertEqual(head.fields['twitter:image'],head.fields['og:image'])
                self.assertEqual(head.fields['og:image'],self.origin+'/assets/clockout-cat.webp')
                self.assertEqual(self.fetch(urlsplit(head.fields['og:image']).path,'HEAD')[:2],(200,'image/webp'))
                self.assertIn(b'<noscript>',body)
            self.assertEqual(Head(self.fetch('/')[2]).lang,'en')
            self.assertEqual(Head(self.fetch('/match')[2]).fields['og:title'],'Illustrate an article')
            self.assertEqual(self.fetch('/nonexistent-website-route')[0],404)

    def test_sitemap_and_private_previews(self):
        with patch.dict(os.environ, {'MOODISLE_PUBLIC_URL':'https://studio.example.test'}):
            status,mime,xml = self.fetch('/sitemap.xml')
            self.assertEqual((status,mime),(200,'application/xml; charset=utf-8'))
            root = ElementTree.fromstring(xml)
            locs = [node.text for node in root.iter('{http://www.sitemaps.org/schemas/sitemap/0.9}loc')]
            self.assertEqual(len(locs),len(set(locs)))
            self.assertTrue(all(x.startswith('https://studio.example.test/') for x in locs))
            paths = {urlsplit(url).path for url in locs}
            self.assertTrue({'/','/zh','/zh/meme/clockout-cat','/meme/clockout-cat','/guides','/c/animals','/c/classic-art','/c/film'} <= paths)
            core = ('find-and-download','article','remix','my-library','email-sign-in')
            for prefix in ('','/zh'):
                guide_paths = {p for p in paths if p.startswith(prefix+'/guides/')}
                self.assertEqual(guide_paths, {prefix+'/guides/'+slug for slug in core})
                legacy = prefix+'/guides/group-ack'
                status,_,body = self.fetch(legacy)
                self.assertEqual(status,200)
                self.assertTrue(Head(body).canonical.endswith(legacy))
            for url in paths:
                path = url.removeprefix('/zh/')
                self.assertFalse(('/'+path.lstrip('/')).startswith(('/media/', '/meme/work-', '/login', '/library', '/dashboard', '/api/', '/en/')))
            status,mime,robots = self.fetch('/robots.txt')
            self.assertEqual((status,mime),(200,'text/plain; charset=utf-8'))
            self.assertIn(b'Sitemap: https://studio.example.test/sitemap.xml', robots)
            self.assertIn(b'Disallow: /zh/meme/work-', robots)
            for path,expected in [('/zh/dashboard',200),('/library',200),('/en/meme/work-upload-confidential',200),
                                  ('/meme/missing-public-asset',404)]:
                status,_,body = self.fetch(path)
                self.assertEqual(status,expected)
                head = Head(body)
                self.assertIn('noindex',head.fields['robots'])
                self.assertNotIn('og:image',head.fields)
                self.assertNotIn('og:url',head.fields)
                self.assertNotIn(b'work-upload-confidential',body)

    def test_prefixed_html_and_crawler_urls(self):
        base='https://studio.example.test/moodisle'
        with patch.dict(os.environ,{'MOODISLE_PUBLIC_URL':base}):
            for path in ('/index.html','/zh/about','/zh/meme/clockout-cat'):
                status,_,page=self.fetch(path)
                self.assertEqual(status,200)
                self.assertEqual(Head(page).fields['app-base'],'/moodisle')
                self.assertIn(b'src="/moodisle/app.js"',page)
                self.assertIn(b'href="/moodisle/favicon.svg"',page)
                self.assertIn(b'href="/moodisle/style.css"',page)
            self.assertEqual(Head(page).canonical,base+'/zh/meme/clockout-cat')
            self.assertEqual(Head(page).fields['og:image'],base+'/assets/clockout-cat.webp')
            self.assertIn(b'src="/moodisle/assets/clockout-cat.webp"',page)
            self.assertIn(b'Disallow: /moodisle/api/',self.fetch('/robots.txt')[2])
            self.assertIn(base.encode()+b'/zh/about',self.fetch('/sitemap.xml')[2])

    def test_metadata_escapes_catalog_text(self):
        original = site_pages.public_items()[0]
        example = dict(original, title_en='Quote " A&B', scene_en='<script id="invalid"></script>')
        with patch.object(site_pages,'catalog',return_value=[example]):
            body,status=site_pages.document('/meme/'+example['id'],'https://studio.example.test')
            self.assertEqual(status,200)
            self.assertNotIn(b'<script id="invalid">',body)
            self.assertEqual(Head(body).fields['og:description'],example['scene_en'])
