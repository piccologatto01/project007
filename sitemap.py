"""Карты текущего сайта и вложенные индексы. Сетевые лимиты общие с обходом."""

import asyncio
import gzip
import io
import zlib
from time import perf_counter
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml.ElementTree import fromstring

from network import current
from page_parser import resolve

MAX_XML = 2 * 1024 * 1024
MAX_MAPS = 5
MAX_URLS = 5000


def unpack(data):
    if data.startswith(b'\x1f\x8b'):
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as archive:
            data = archive.read(MAX_XML + 1)
    if len(data) > MAX_XML:
        raise ValueError('Слишком большая карта')
    return data


def parse_xml(data):
    root = fromstring(unpack(data), forbid_dtd=True)
    tag = root.tag.split('}')[-1]
    if tag not in ('urlset', 'sitemapindex'):
        raise ValueError('Неизвестный формат карты')
    item = 'sitemap' if tag == 'sitemapindex' else 'url'
    nodes = root.iterfind('./{*}' + item + '/{*}loc')
    return tag, [e.text.strip() for e in nodes if e.text][:MAX_URLS]


async def download(client, url):
    current.set({'start': perf_counter()})
    async with client.stream('GET', url) as response:
        response.raise_for_status()
        data = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=16384):
            data.extend(chunk)
            if len(data) > MAX_XML:
                raise ValueError('Слишком большая карта')
        return await asyncio.to_thread(parse_xml, bytes(data))


def internal(start, url):
    return (url and url.scheme == start.scheme and url.netloc == start.netloc
            and len(str(url)) <= 2048)


class Maps:
    def __init__(self, crawler, queue, bot):
        self.crawler = crawler
        self.queue = queue
        self.bot = bot
        self.visited = set()
        self.todo = list(crawler.rules.sitemaps) or ['/sitemap.xml']
        self.stats = {'read': 0, 'added': 0, 'warnings': []}

    def add(self, address, kind, values):
        if kind == 'sitemapindex':
            self.todo.extend(values[:MAX_MAPS])
            return
        parent = dict(url=str(address), depth=0)
        for value in values:
            if self.stats['added'] >= MAX_URLS:
                break
            self.queue.add(resolve(address, value), parent)
            self.stats['added'] = len(self.queue.seen) - 1

    async def load(self, url):
        if not self.crawler.rules.can_fetch(str(url), self.bot):
            raise ValueError('Запрещено в robots.txt')
        await self.crawler.signal('sitemap', url=str(url))
        kind, values = await self.crawler.request(download, url)
        self.stats['read'] += 1
        self.add(url, kind, values)

    async def attempt(self, url):
        try:
            await self.load(url)
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            self.stats['warnings'].append(f'{url} — HTTP {code}')
            self.crawler.stopped = code == 429
        except (ValueError, ParseError, OSError, EOFError, httpx.HTTPError,
                LookupError, zlib.error) as exc:
            self.stats['warnings'].append(f'{url} — {type(exc).__name__}')

    async def run(self):
        while self.todo and len(self.visited) < MAX_MAPS:
            if self.crawler.stopped or self.stats['added'] >= MAX_URLS:
                break
            url = resolve(self.queue.start, self.todo.pop(0))
            if not internal(self.queue.start, url) or url in self.visited:
                continue
            self.visited.add(url)
            await self.attempt(url)
        return self.stats
