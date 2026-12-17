'''Загрузка страниц и обход сайта в ширину (BFS)'''

from collections import deque
from dataclasses import dataclass
from time import perf_counter, sleep
import httpx
from protego import Protego
from page_parser import parse_html, resolve

BOT = 'StudyPages/1.0'
MAX_BYTES = 8 * 1024 * 1024
FILES = ('.pdf', '.zip', '.jpg', '.jpeg', '.png', '.gif', '.svg', '.webp', '.mp4', '.mp3')
RETRY = (httpx.TimeoutException, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError)
MESSAGES = {401: 'нужен вход', 403: 'доступ запрещён', 404: 'не найдена', 429: 'слишком много запросов, обход остановлен', 500: 'ошибка сервера'}


@dataclass
class Page:
    result: str
    code: int | None = None
    note: str = ''
    target: str = ''
    links: tuple = ()
    title: str = ''
    size_bytes: int | None = None
    response_ms: float | None = None

    def add_links(self, queue, seen, source, depth):
        for link in self.links:
            if not link or link.scheme != source.scheme:
                continue
            if link.netloc != source.netloc:
                continue
            if link.path.lower().endswith(FILES):
                continue
            # Множество хранит найденные пути вместе с параметрами.
            if link.raw_path not in seen:
                seen.add(link.raw_path)
                queue.append((link, source, depth + 1))


def retry_get(fetch, delay):
    # При обрыве загружаем страницу заново, не склеивая части ответов.
    try:
        return fetch()
    except RETRY:
        sleep(delay)
    return fetch()


def read_rules(client, start):
    url = start.join('/robots.txt')
    response = retry_get(lambda: client.get(url, follow_redirects=False), 1)
    if response.status_code in (404, 410):
        return Protego.parse(''), 1
    response.raise_for_status()
    rules = Protego.parse(response.text)
    delay = max(1, rules.crawl_delay(BOT) or 0)
    rate = rules.request_rate(BOT)
    if rate and rate.requests:
        delay = max(delay, rate.seconds / rate.requests)
    return rules, delay


def read_html(url, response):
    body = bytearray()
    for chunk in response.iter_bytes(chunk_size=16384):
        body.extend(chunk)
        if len(body) > MAX_BYTES:
            return Page('пропущена', response.status_code, 'больше 8 МиБ')
    html = body.decode(response.encoding or 'utf-8', errors='replace')
    page = Page('доступна', response.status_code, size_bytes=len(body))
    page.title, page.links = parse_html(url, html)
    return page


def parse_response(url, response):
    code = response.status_code
    if response.has_redirect_location:
        target = resolve(url, response.headers['location'])
        if not target:
            return Page('ошибка', code, 'неверный адрес перенаправления')
        return Page('перенаправление', code, '', str(target), (target,))
    mime = response.headers.get('content-type', '').split(';')[0].strip()
    if mime.lower() not in ('text/html', 'application/xhtml+xml'):
        return Page('пропущена', response.status_code, 'нет HTML')
    return Page('ошибка', code) if code == 429 else read_html(url, response)


def check_page(client, url):
    # От GET до заголовков ответа. Пауза и разбор HTML в замер не входят.
    started = perf_counter()
    with client.stream('GET', url, follow_redirects=False) as response:
        elapsed = perf_counter() - started
        page = parse_response(url, response)
        if not response.is_success and not response.has_redirect_location:
            page.result, page.links = 'ошибка', ()
            page.note = MESSAGES.get(page.code, f'HTTP {page.code}')
        page.response_ms = round(elapsed * 1000, 2)
        return page


def inspect_page(client, url, rules, delay):
    if not rules.can_fetch(str(url), BOT):
        return Page('пропущена', note='robots.txt')
    sleep(delay)
    try:
        return retry_get(lambda: check_page(client, url), delay)
    except httpx.TimeoutException:
        return Page('ошибка', note='тайм-аут после двух попыток')
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as err:
        reason = 'соединение прервано' if isinstance(err, RETRY) else 'сбой'
        return Page('ошибка', note=f'{reason} ({type(err).__name__})')


# BFS: первый адрес берём слева, новые добавляем справа.
def walk(client, start, rules, delay, report, max_depth=None):
    queue, seen = deque([(start, '', 0)]), {start.raw_path}
    while queue and (not report.limit or report.counts.total() < report.limit):
        url, source, depth = queue.popleft()
        report.begin(url, depth)
        page = inspect_page(client, url, rules, delay)
        report.record(url, source, page, depth)
        if page.code == 429:
            break
        if max_depth is None or depth < max_depth:
            page.add_links(queue, seen, url, depth)
    return len(queue)
