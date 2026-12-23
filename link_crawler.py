"""Асинхронный обход в ширину с общей паузой для запросов к сайту."""

import asyncio
import socket
from time import perf_counter

import httpx
from protego import Protego

import resources
from details import read_headers
from sitemap import Maps
from network import current, elapsed, transport
from page_parser import FILES, parse_html, resolve

BOT = 'StudyPages/2.0'
MAX_BYTES = 8 * 1024 * 1024
MESSAGES = {401: 'Нужен вход', 403: 'Доступ запрещён', 404: 'Не найдена',
            429: 'Слишком много запросов', 500: 'Ошибка сервера'}
RETRY = (httpx.TimeoutException, httpx.ReadError, httpx.WriteError,
         httpx.RemoteProtocolError, TimeoutError)
FAILURES = (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError)


def site(value):
    url = resolve(httpx.URL(), value)
    if not url or url.port is not None or len(str(url)) > 2048:
        raise ValueError('Укажи адрес HTTP или HTTPS со стандартным портом')
    return url


def problem(error):
    if isinstance(error, (httpx.TimeoutException, TimeoutError)):
        return 'Истекло время ожидания'
    if isinstance(error, socket.gaierror):
        return 'Не удалось определить IP-адрес'
    if isinstance(error, httpx.HTTPStatusError):
        return f'HTTP {error.response.status_code}'
    if isinstance(error, ValueError):
        return str(error)
    return f'Ошибка соединения ({type(error).__name__})'


def row(item):
    url, source, depth = item
    return dict(url=str(url), source=source, depth=depth, result='ошибка',
                reason='', target='', title='', http=None, size_bytes=None,
                response_ms=None, dns_ms=None, tcp_ms=None, tls_ms=None,
                ttfb_ms=None, download_ms=None, http_version=None,
                tls_version=None, cert_expires=None, headers={}, cache=None,
                text_hash=None, changed=None, previous_id=None)


async def body(response, maximum):
    data = bytearray()
    async for block in response.aiter_bytes(chunk_size=16384):
        if len(data) + len(block) > maximum:
            return None
        data.extend(block)
    try:
        text = data.decode(response.encoding or 'utf-8', errors='replace')
    except LookupError:
        text = data.decode('utf-8', errors='replace')
    return text, len(data)


async def rules_for(client, start):
    async with client.stream('GET', start.join('/robots.txt')) as response:
        if response.status_code in (404, 410):
            return Protego.parse('')
        response.raise_for_status()
        content = await body(response, 1024 * 1024)
        if content is None:
            raise ValueError('Размер robots.txt больше 1 МиБ')
        return Protego.parse(content[0])


def interval(rules):
    delay = max(1, rules.crawl_delay(BOT) or 0)
    rate = rules.request_rate(BOT)
    if rate and rate.requests:
        delay = max(delay, rate.seconds / rate.requests)
    return delay


def redirected(response, page):
    target = resolve(response.url, response.headers['location'])
    if not target:
        page['reason'] = 'Некорректный адрес перенаправления'
        return ()
    page.update(result='перенаправление', target=str(target))
    return (target,)


async def html(response, page):
    started = perf_counter()
    content = await body(response, MAX_BYTES)
    if content is None:
        page.update(result='пропущена', reason='Больше 8 МиБ')
        return ()
    page.update(download_ms=elapsed(started), size_bytes=content[1])
    url = response.url
    fields, links = await asyncio.to_thread(parse_html, url, content[0])
    page.update(fields)
    return links


async def parse(response, page):
    code = response.status_code
    if response.has_redirect_location:
        return redirected(response, page)
    if not response.is_success:
        page['reason'] = MESSAGES.get(code, f'HTTP {code}')
        return ()
    mime = response.headers.get('content-type', '').split(';')[0].strip()
    if mime.lower() not in ('text/html', 'application/xhtml+xml'):
        page.update(result='пропущена', reason='Нет HTML')
        return ()
    return await html(response, page)


async def fetch(client, page):
    page.update(row((page['url'], page['source'], page['depth'])))
    page['start'] = perf_counter()
    current.set(page)
    try:
        async with client.stream('GET', page['url']) as response:
            page.update(http=response.status_code,
                        response_ms=elapsed(page['start']))
            read_headers(response, page)
            return await parse(response, page)
    finally:
        page.pop('start', None)


class Queue:
    def __init__(self, start, limit, depth, files=None):
        self.start = start
        self.remaining = limit
        self.max_depth = depth
        self.seen = {start.raw_path}
        self.items = [(start, '', 0)]
        self.pages = []
        self.files = {}
        self.file_report = files

    def add(self, link, parent):
        if not link or link.scheme != self.start.scheme:
            return
        if link.netloc != self.start.netloc or link.raw_path in self.seen:
            return
        if link.path.lower().endswith(FILES) or len(str(link)) > 2048:
            return
        self.seen.add(link.raw_path)
        self.items.append((link, parent['url'], parent['depth'] + 1))

    def record(self, page, links):
        if self.file_report is not None:
            resources.collect(self.files, page)
        else:
            page.pop('_files', None)
        self.pages.append(page)
        self.remaining -= 1
        if self.max_depth is None or page['depth'] < self.max_depth:
            for link in links:
                self.add(link, page)


class Crawler:
    def __init__(self, client, workers, notify, flow, maps):
        self.flow = flow
        self.maps = maps
        self.client = client
        self.workers = workers
        self.notify = notify
        self.lock = asyncio.Lock()
        self.stopped = False
        self.delay = 1
        self.last = 0

    async def signal(self, kind, **data):
        if self.flow:
            await self.flow.send(kind, **data)

    async def wait(self):
        async with self.lock:
            if not self.stopped:
                pause = self.last + self.delay - perf_counter()
                await asyncio.sleep(max(0, pause))
            if self.flow:
                await self.flow.ready.wait()
            self.last = perf_counter()
            return not self.stopped

    async def request(self, action, *args):
        for attempt in range(2):
            if not await self.wait():
                return None
            try:
                async with asyncio.timeout(30):
                    return await action(self.client, *args)
            except RETRY:
                if attempt:
                    raise

    def allowed(self, url):
        return self.rules.can_fetch(url, BOT)

    async def check_file(self, start, item):
        if self.flow:
            await self.flow.ready.wait()
        try:
            await resources.check(self, start, item)
        except FAILURES as error:
            item.update(http=None, reason=problem(error),
                        mime='', response_ms=None)
        self.stopped = item['http'] == 429

    async def inspect(self, item):
        page = row(item)
        if not self.allowed(page['url']):
            page.update(result='пропущена', reason='robots.txt')
            return page, ()
        try:
            links = await self.request(fetch, page)
        except FAILURES as error:
            page.update(result='ошибка', reason=problem(error))
            return page, ()
        self.stopped = self.stopped or page['http'] == 429
        return (page, links) if links is not None else None

    async def visit(self, item):
        if self.flow:
            await self.flow.ready.wait()
        result = await self.inspect(item)
        if result:
            await self.progress(result[0])
        return result

    async def progress(self, page):
        fields = ('url', 'result', 'http', 'response_ms')
        await self.signal('page', **{key: page[key] for key in fields})

    async def blocked(self, queue, reason, result='ошибка'):
        page = row(queue.items.pop(0))
        page.update(reason=reason, result=result)
        queue.record(page, ())
        await self.progress(page)
        if self.notify:
            self.notify(page)

    async def batch(self, queue):
        n = min(self.workers, queue.remaining)
        layer = queue.items[:n if queue.pages else 1]
        results = await asyncio.gather(*(self.visit(i) for i in layer))
        for result in results:
            if result:
                queue.record(*result)
                if self.notify:
                    self.notify(result[0])
        pending = [p for p, r in zip(layer, results) if r is None]
        queue.items[:len(layer)] = pending

    async def run(self, queue):
        await self.signal('rules')
        await self.load_rules(queue)
        if self.maps is not None and queue.items:
            await self.load_maps(queue)
        while queue.items and queue.remaining and not self.stopped:
            await self.batch(queue)
        if queue.file_report is not None:
            await resources.run(self, queue, queue.file_report)

    async def load_maps(self, queue):
        if queue.max_depth == 0 or queue.remaining <= 1:
            return
        self.maps.update(await Maps(self, queue, BOT).run())
        if self.stopped:
            reason = 'Сервер ограничил запросы к карте сайта (HTTP 429)'
            await self.blocked(queue, reason, 'пропущена')

    async def load_rules(self, queue):
        current.set({'start': perf_counter()})
        try:
            self.rules = await self.request(rules_for, queue.start)
        except FAILURES as error:
            return await self.blocked(queue, 'robots.txt — ' + problem(error))
        self.delay = interval(self.rules)


async def walk(start, limit, depth, workers, notify=None, adapter=None,
               flow=None, maps=None, files=None):
    queue = Queue(start, limit if limit else float('inf'), depth, files)
    headers = {'User-Agent': BOT, 'Accept-Encoding': 'identity'}
    async with httpx.AsyncClient(transport=adapter or transport(),
                                 headers=headers, timeout=20,
                                 trust_env=False) as client:
        await Crawler(client, workers, notify, flow, maps).run(queue)
    return queue.pages, len(queue.items)
