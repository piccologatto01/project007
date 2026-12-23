"""Изолированные проверки HTTP-интерфейса, без внешних сайтов."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import api
import link_crawler as crawler
import storage


def response(request):
    path = request.url.path
    if path == '/robots.txt':
        return httpx.Response(404)
    if path == '/':
        html = '<title>=1+1</title><a href="/lost">x</a>'
        return httpx.Response(200, html=html)
    return httpx.Response(404)


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        db = Path(folder) / 'test.db'
        self.enterContext(patch.object(storage, 'DB', db))
        self.enterContext(patch('link_crawler.interval', return_value=0))
        mock = httpx.MockTransport(response)
        self.enterContext(patch('link_crawler.transport', return_value=mock))
        adapter = httpx.ASGITransport(app=api.app)
        url = 'http://localhost'
        client = httpx.AsyncClient(transport=adapter, base_url=url)
        self.client = await self.enterAsyncContext(client)

    async def create(self):
        r = await self.client.post('/checks', json={'url': 'https://a.org/'})
        self.assertEqual(r.status_code, 201)
        return r.json()

    async def test_health(self):
        response = await self.client.get('/health')
        self.assertEqual(response.json(), {'status': 'ok'})
        self.assertIn('Проверка сайта', (await self.client.get('/')).text)

    async def test_create_check(self):
        result = await self.create()
        self.assertEqual(result['total'], 2)
        self.assertEqual(result['counts'], {'доступна': 1, 'ошибка': 1})
        self.assertEqual(storage.load(1), result)
        self.assertEqual((await self.client.get('/checks/1')).json(), result)
        checks = (await self.client.get('/checks')).json()['checks']
        self.assertEqual(checks[0]['id'], result['id'])

    async def test_invalid_limit(self):
        for params in [{'limit': 0}, {'depth': -1}, {'workers': 10}]:
            r = await self.client.post('/checks', json=params)
            self.assertEqual(r.status_code, 422)

    async def test_unknown_check(self):
        for suffix in ('', '/errors', '/export'):
            r = await self.client.get('/checks/1' + suffix)
            self.assertEqual(r.status_code, 404)

    async def test_reports(self):
        await self.create()
        await self.create()
        r = await self.client.get('/compare?first=2&second=1')
        self.assertEqual(r.json()['common'], 2)
        r = await self.client.get('/checks/1/errors')
        self.assertEqual(r.json()['errors'][0]['http'], 404)
        s = (await self.client.get('/statistics')).json()['sites'][0]
        self.assertEqual(s['availability'], 100)
        self.assertEqual(s['total'], 2)

    async def test_export(self):
        await self.create()
        r = await self.client.get('/checks/1/export')
        text = r.content.decode('utf-8-sig')
        self.assertIn('DNS, мс', text)
        self.assertIn("'=1+1", text)
        self.assertIn('https://a.org/lost', text)
        self.assertIn('attachment', r.headers['content-disposition'])

    async def upload(self, content, name='list.csv'):
        files = {'file': (name, content)}
        return await self.client.post('/import', files=files)

    async def test_import(self):
        text = 'url,name\nhttps://a.org/,a\nhttps://a.org/,b\nhttps://b.org/,c'
        r = await self.upload(text)
        self.assertEqual(r.json()['count'], 2)
        self.assertEqual(len(storage.targets()), 2)
        self.assertEqual(storage.history(), [])
        await self.client.delete('/sites/1')
        self.assertEqual(len(storage.targets()), 1)

    async def test_import_invalid(self):
        r = await self.upload('https://a.org/\nfile:///tmp/example')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(storage.targets(), [])
        self.assertEqual((await self.upload('x', 'x.exe')).status_code, 415)
        self.assertEqual((await self.upload('x'*140000)).status_code, 413)

    async def test_schedule(self):
        import pages
        import asyncio
        await self.client.post('/sites', json={'url': 'https://a.org/'})
        await asyncio.to_thread(pages.monitor)
        self.assertEqual(storage.history()[0]['origin'], 'cron')
        self.assertEqual(storage.load(1)['total'], 1)

    async def test_source(self):
        headers = {'Origin': 'https://foreign.example'}
        r = await self.client.post('/checks', headers=headers, json={})
        self.assertEqual(r.status_code, 403)
        with self.assertRaises(ValueError):
            crawler.site('https://a.org:8080/')
