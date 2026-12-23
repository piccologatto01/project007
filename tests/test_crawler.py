import asyncio
import unittest
from unittest.mock import patch

import httpx

import link_crawler as crawler
import network
import reports


class CrawlTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.paths = []
        self.active = self.peak = 0
        self.rules = 'User-agent: *\nDisallow: /private'
        self.graph = {'/': ['/a', '/b', '/a#top', '/private', '/f.pdf',
                            'https://foreign.example/page'],
                      '/a': ['/c'], '/b': ['/c'], '/c': ['/']}
        self.enterContext(patch('link_crawler.interval', return_value=0))

    async def handler(self, request):
        path = request.url.path
        self.paths.append(path)
        if path == '/robots.txt':
            return httpx.Response(200, text=self.rules)
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(.01)
        self.active -= 1
        links = ''.join(f'<a href="{p}">x</a>' for p in self.graph[path])
        return httpx.Response(200, html=links)

    async def visit(self, workers=3, limit=10, depth=3, handler=None):
        adapter = httpx.MockTransport(handler or self.handler)
        url = crawler.site('https://example.org/')
        return await crawler.walk(url, limit, depth, workers, adapter=adapter)

    async def test_bfs(self):
        rows, pending = await self.visit()
        self.assertEqual(self.paths, ['/robots.txt', '/', '/a', '/b', '/c'])
        self.assertEqual([r['depth'] for r in rows], [0, 1, 1, 1, 2])
        self.assertEqual(rows[3]['reason'], 'robots.txt')
        self.assertEqual(self.peak, 2)
        self.assertEqual(pending, 0)

    async def test_limit(self):
        rows, pending = await self.visit(limit=2)
        self.assertEqual(len(rows), 2)
        self.assertEqual(pending, 3)
        self.assertEqual(self.paths[-1], '/a')

    async def test_sequential(self):
        rows, pending = await self.visit(workers=1, depth=1)
        self.assertEqual(len(rows), 4)
        self.assertEqual(self.peak, 1)
        self.assertEqual(pending, 0)

    async def test_rate_limit(self):
        async def limited(request):
            if request.url.path == '/a':
                return httpx.Response(429)
            return await self.handler(request)
        rows, pending = await self.visit(workers=1, handler=limited)
        self.assertEqual(rows[-1]['http'], 429)
        self.assertEqual(pending, 2)
        self.assertNotIn('/b', self.paths)

    async def test_robots_error(self):
        rows, _ = await self.visit(handler=lambda req: httpx.Response(500))
        self.assertEqual(rows[0]['result'], 'ошибка')
        self.assertIn('robots.txt', rows[0]['reason'])

    async def test_retry(self):
        self.tries = 0
        async def broken(request):
            if request.url.path == '/':
                self.tries += 1
                raise httpx.ReadTimeout('timeout')
            return await self.handler(request)
        pages, _ = await self.visit(handler=broken)
        self.assertEqual(self.tries, 2)
        self.assertEqual(pages[0]['result'], 'ошибка')

    async def test_no_private(self):
        for ip in ('::1', '127.0.0.1', '192.168.0.1', '169.254.169.254'):
            self.assertFalse(network.public_ip(ip))
        with self.assertRaises(ValueError):
            await network.addresses('127.0.0.1', 80)

    async def test_first_byte(self):
        data = {'start': 10, 'ttfb_ms': None}
        network.current.set(data)
        stream = network.TimedStream(FakeStream())
        with patch('network.perf_counter', return_value=10.125):
            await stream.read()
        await stream.read()
        self.assertEqual(data['ttfb_ms'], 125)


class FakeStream:
    async def read(self):
        return b'data'


class StatsTests(unittest.TestCase):
    def test_events(self):
        values = [100, None, None, 450, 430]
        records = [dict(id=i, started=f'2026-12-01T0{i}:00:00+00:00',
                        response_ms=ms, result='доступна' if ms else 'ошибка')
                   for i, ms in enumerate(values)]
        data = reports.statistics('https://example.org/', records)
        self.assertEqual(data['availability'], 60)
        self.assertEqual(data['outages'][0]['seconds'], 7200)
        self.assertEqual(len(data['slowdowns']), 1)
        open_case = reports.statistics('x', records[:2])
        self.assertTrue(open_case['outages'][0]['ongoing'])

    def test_comparison(self):
        good = dict(url='a', result='доступна', response_ms=100)
        bad = dict(url='b', result='ошибка', response_ms=None)
        first = dict(id=1, url='a', started='a', pages=[good, bad])
        second = dict(id=2, url='a', started='b',
                      pages=[dict(bad, url='a'), dict(good, url='b')])
        diff = reports.compare(first, second)
        self.assertEqual(diff['new_errors'], ['a'])
        self.assertEqual(diff['fixed'], ['b'])
