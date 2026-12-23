"""Примеры двух версий сайта. Реальных сетевых запросов нет."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import api
import storage
import text_changes

URL = 'https://example.org/'
CONTENT = """
<title>Новости</title>
<a href="/one">Курс</a><a href="/two">Ещё</a><a href="/blank">О нас</a>
<a href="/guide.pdf#page=1">Скачать</a>
<img src="/logo.svg" srcset="/logo.svg 1x, /missing.png 2x">
<img src="/secret/a.png">
<img src="https://other.example.org/b.jpg">
<a href="/archive.ZIP?lang=ru">Архив</a>
"""
PATHS = {
    '/': CONTENT,
    '/one': 'Курс начнётся в понедельник.',
    '/two': '<h1>Курс   начнётся в понедельник.</h1><script>x</script>',
    '/blank': '<style>body{}</style>',
}


def file_response(path):
    if path == '/guide.pdf':
        return httpx.Response(200, headers={'Content-Type': 'application/pdf'})
    if path == '/logo.svg':
        return httpx.Response(200, headers={'Content-Type': 'image/svg+xml'})
    if path == '/archive.ZIP':
        return httpx.Response(302, headers={'location': '/missing.zip'})
    if path == '/limited':
        return httpx.Response(429)
    if path == '/ext':
        return httpx.Response(302, headers={'location': 'https://outside.io/'})
    return httpx.Response(404)


class ContentTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, 'DB', root / 'test.sqlite3'))
        self.enterContext(patch('link_crawler.interval', return_value=0))
        self.pages = PATHS.copy()
        self.requests = []
        adapter = httpx.MockTransport(self.handle)
        mock = patch('link_crawler.transport', return_value=adapter)
        self.enterContext(mock)
        self.client = self.enterContext(TestClient(api.app))

    def handle(self, request):
        self.assertEqual(request.url.host, 'example.org')
        path = request.url.path
        self.requests.append(path)
        if path == '/robots.txt':
            rules = 'User-agent: *\nDisallow: /secret'
            return httpx.Response(200, text=rules)
        if path in self.pages:
            return httpx.Response(200, html=self.pages[path])
        return file_response(path)

    def check_site(self, **opts):
        response = self.client.post('/checks', json=dict(url=URL, **opts))
        self.assertEqual(response.status_code, 201)
        result = response.json()
        self.assertEqual(result, storage.load(result['id']))
        return result

    def test_duplicate_groups(self):
        self.pages['/'] += '<a href="/empty">Пусто</a>'
        self.pages['/empty'] = '<script>0</script>'
        result = self.check_site()
        self.assertEqual(result['duplicates'], [[URL+'one', URL+'two']])
        self.assertEqual(result['total'], 5)
        self.assertIsNone(result['files'])
        self.assertNotIn('/logo.svg', self.requests)
        self.assertNotIn('/guide.pdf', self.requests)

    def test_files(self):
        result = self.check_site(files=True, limit=1)
        self.assertEqual(result['total'], 1)
        items = result['files']['items']
        codes = [i['http'] for i in items]
        self.assertEqual(codes, [200, 200, 404, None, 404])
        self.assertEqual(items[3]['reason'], 'robots.txt')
        self.assertEqual(items[4]['target'], URL+'missing.zip')
        self.assertEqual(items[4]['source'], URL)
        self.assertEqual(self.requests.count('/logo.svg'), 1)
        errors = self.client.get('/checks/1/errors').json()
        self.assertEqual(len(errors['files']), 2)

    def test_limit_and_base(self):
        self.pages['/'] = '<base href="/art/">' + ''.join(
            f'<img src="{i}.png">' for i in range(11))
        files = self.check_site(files=True, depth=0)['files']
        self.assertTrue(files['truncated'])
        self.assertEqual(len(files['items']), 10)
        self.assertIn('/art/0.png', self.requests)
        self.assertNotIn('/art/10.png', self.requests)

    def test_redirect_and_429(self):
        self.pages['/'] = ('<img src="/ext"><a download href="/limited">x</a>'
                           '<img src="/late.png">')
        result = self.check_site(files=True)['files']
        self.assertTrue(result['stopped'])
        self.assertEqual(result['items'][0]['result'], 'пропущен')
        self.assertEqual(result['items'][1]['http'], 429)
        self.assertNotIn('/late.png', self.requests)

    def test_html_as_image(self):
        self.pages['/'] = '<img src="/one">'
        result = self.check_site(files=True)['files']['items'][0]
        self.assertEqual(result['result'], 'ошибка')
        self.assertIn('HTML', result['reason'])

    def test_comparison(self):
        self.check_site()
        self.pages['/one'] = 'Курс начнётся в среду.'
        self.check_site()
        self.pages['/one'] = 'Курс начнётся в пятницу.'
        self.check_site()
        params = dict(first=1, second=3, url=URL+'one')
        result = self.client.get('/text-diff', params=params).json()
        part = result['groups'][0][-1]
        self.assertEqual(part['before'], 'понедельник.')
        self.assertEqual(part['after'], 'пятницу.')
        self.assertEqual(storage.load(3)['pages'][1]['previous_id'], 2)

    def test_legacy(self):
        self.check_site()
        with storage.connection() as db:
            db.execute('DELETE FROM snapshots')
            db.execute('DELETE FROM files')
        self.check_site()
        self.assertIsNone(storage.load(1)['files'])
        self.assertFalse(storage.text_diff(1, 2, URL)['available'])

    def test_large_text(self):
        old = text_changes.snapshot('x' * text_changes.MAX_TEXT)
        new = text_changes.snapshot('x' * text_changes.MAX_TEXT + 'y')
        result = text_changes.diff(old, new)
        self.assertTrue(result['clipped'])
        self.assertFalse(result['groups'])

    def test_exports(self):
        self.check_site(files=True)
        data = self.client.get('/checks/1/export').content.decode('utf-8-sig')
        self.assertIn('Группа дубликатов', data)
        self.assertIn(URL+'missing.png', data)
        pdf = self.client.get('/checks/1/pdf')
        self.assertTrue(pdf.content.startswith(b'%PDF'))

    def test_live_files(self):
        with self.client.websocket_connect('/ws/checks') as ws:
            ws.send_json(dict(url=URL, limit=1, files=True))
            updates = [ws.receive_json() for _ in range(10)]
        self.assertEqual(updates[-1]['type'], 'complete')
        files = [e for e in updates if e['type'] == 'file']
        self.assertEqual(len(files), 5)
        self.assertEqual(files[-1]['done'], 1)
        self.assertNotIn('/secret/a.png', self.requests)
        self.assertEqual(len(storage.load(1)['files']['items']), 5)

    def test_diff_add_remove(self):
        old = text_changes.snapshot('Текст без вставки')
        new = text_changes.snapshot('Текст почти без вставки')
        added = text_changes.diff(old, new)['groups'][0][1]
        removed = text_changes.diff(new, old)['groups'][0][1]
        self.assertEqual(added, dict(before='', after='почти', edited=True))
        self.assertEqual(removed, dict(before='почти', after='', edited=True))
