import gzip
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import api
import details
import reports
import sitemap
import storage

URL = 'https://example.org/'
INDEX = """<sitemapindex>
<sitemap><loc>/one.xml.gz</loc></sitemap></sitemapindex>"""
MAP = """<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://example.org/from-map</loc></url>
<url><loc>https://example.org/from-map#same</loc></url>
<url><loc>https://other.org/</loc></url>
<url><loc>https://example.org/blocked</loc></url>
</urlset>"""


class UpdateTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, 'DB', root / 'test.sqlite3'))
        self.paths = []
        self.body = 'О проекте'
        self.enterContext(patch('link_crawler.interval', return_value=0))
        transport = httpx.MockTransport(self.handle)
        mock = patch('link_crawler.transport', return_value=transport)
        self.enterContext(mock)
        self.client = self.enterContext(TestClient(api.app))

    def handle(self, request):
        path = request.url.path
        self.paths.append(path)
        if path == '/robots.txt':
            rules = 'User-agent: *\nDisallow: /blocked'
            return httpx.Response(200, text=rules)
        if path == '/sitemap.xml':
            return httpx.Response(200, text=INDEX)
        if path == '/one.xml.gz':
            return httpx.Response(200, content=gzip.compress(MAP.encode()))
        headers = {'Cache-Control': 'public, max-age=60', 'Set-Cookie': 'a=1'}
        return httpx.Response(200, html=self.body, headers=headers)

    def check_site(self, **kwargs):
        result = self.client.post('/checks', json=dict(url=URL, **kwargs))
        self.assertEqual(result.status_code, 201)
        return result.json()

    def test_sitemap(self):
        report = self.check_site(sitemap=True)
        self.assertEqual(report['sitemap']['read'], 2)
        self.assertEqual(report['sitemap']['added'], 2)
        self.assertEqual(report['pages'][2]['result'], 'пропущена')
        self.assertEqual(self.paths, ['/robots.txt', '/sitemap.xml',
                                      '/one.xml.gz', '/', '/from-map'])
        self.assertEqual(report, storage.load(1))

    def test_sitemap_depth(self):
        self.check_site(sitemap=True, depth=0)
        self.assertEqual(self.paths, ['/robots.txt', '/'])

    def test_forbidden_xml(self):
        with self.assertRaises(ValueError):
            sitemap.parse_xml(b'<!DOCTYPE data><urlset/>')
        with self.assertRaises(ValueError):
            sitemap.parse_xml(gzip.compress(b'x' * (sitemap.MAX_XML+1)))

    def test_headers(self):
        page = self.check_site()['pages'][0]
        self.assertNotIn('Set-Cookie', page['headers'])
        self.assertEqual(page['headers']['Cache-Control'],
                         'public, max-age=60')
        self.assertIn('60', page['cache'])
        control = {'Cache-Control': 'no-store'}
        self.assertIn('запрещено', details.cache_info(control))

    def test_text_changes(self):
        old = self.check_site()
        self.assertIsNone(old['pages'][0]['changed'])
        self.body = 'О   проекте <script>new()</script>'
        self.assertFalse(self.check_site()['pages'][0]['changed'])
        self.body = 'Новый текст'
        new = self.check_site()
        self.assertTrue(new['pages'][0]['changed'])
        self.assertEqual(new['pages'][0]['previous_id'], 2)
        self.assertTrue(reports.compare(old, new)['pages'][0]['changed'])
        self.assertIsNone(reports.difference('x', dict(old['pages'][0],
                          text_hash=None), new['pages'][0])['changed'])

    def test_pdf(self):
        self.check_site()
        result = self.client.get('/checks/1/pdf')
        self.assertEqual(result.headers['content-type'], 'application/pdf')
        self.assertTrue(result.content.startswith(b'%PDF'))
        self.assertEqual(self.client.get('/checks/42/pdf').status_code, 404)

    def test_progress(self):
        with self.client.websocket_connect('/ws/checks') as socket:
            socket.send_json({'url': URL, 'limit': 1})
            events = [socket.receive_json() for _ in range(5)]
            expected = ['started', 'rules', 'page', 'saving', 'complete']
            self.assertEqual([e['type'] for e in events], expected)
            self.assertEqual(events[2]['done'], 1)
            self.assertEqual(events[-1]['id'], 1)

    def test_stop(self):
        with patch('link_crawler.interval', return_value=30):
            with self.client.websocket_connect('/ws/checks') as socket:
                socket.send_json({'url': URL})
                self.assertEqual(socket.receive_json()['type'], 'started')
                self.assertEqual(socket.receive_json()['type'], 'rules')
                for action, state in [('pause','paused'), ('resume','resumed'),
                                      ('cancel','cancelled')]:
                    socket.send_text(action)
                    self.assertEqual(socket.receive_json()['type'], state)
        self.assertEqual(storage.history(), [])
        self.assertNotIn('/', self.paths)

    def test_paused(self):
        with patch('link_crawler.interval', return_value=0.12):
            with self.client.websocket_connect('/ws/checks') as socket:
                socket.send_json({'url': URL})
                socket.receive_json()
                socket.receive_json()
                socket.send_text('pause')
                self.assertEqual(socket.receive_json()['type'], 'paused')
                socket.send_text('resume')
                for event in ['resumed', 'page', 'saving', 'complete']:
                    self.assertEqual(socket.receive_json()['type'], event)

    def test_map_rate_limit(self):
        with patch('sitemap.download', self.limited_map):
            report = self.check_site(sitemap=True)
        self.assertEqual(self.paths, ['/robots.txt'])
        self.assertEqual(report['counts'], {'пропущена': 1})
        self.assertIn('429', report['pages'][0]['reason'])
        self.assertIsNone(report['pages'][0]['http'])

    async def limited_map(self, client, url):
        request = httpx.Request('GET', url)
        httpx.Response(429, request=request).raise_for_status()
