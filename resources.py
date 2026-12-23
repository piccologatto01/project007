"""Проверка доступности файлов по заголовкам без сохранения содержимого."""

from time import perf_counter

from network import current, elapsed
from page_parser import resolve

MAX_FILES = 10


def collect(items, page):
    for url, kind in page.pop('_files', ()):
        if len(items) > MAX_FILES:
            break
        if url not in items:
            items[url] = dict(url=url, kind=kind, source=page['url'],
                              http=None, response_ms=None, target='',
                              reason='', mime='', result='ошибка')


async def probe(client, url):
    start = perf_counter()
    current.set({'start': start})
    async with client.stream('GET', url) as response:
        headers = response.headers
        mime = headers.get('content-type', '').split(';')[0].strip().lower()
        redirecting = response.has_redirect_location
        location = headers.get('location') if redirecting else None
        return response.status_code, mime, location, elapsed(start)


def classify(item, code, mime):
    if not 200 <= code < 300:
        item['reason'] = f'HTTP {code}'
    elif code in (204, 205):
        item['reason'] = 'Пустой ответ'
    elif mime in ('text/html', 'application/xhtml+xml'):
        item['reason'] = 'Вместо файла сервер вернул HTML'
    elif (item['kind'] == 'Изображение' and mime
          and not mime.startswith('image/')):
        item['reason'] = 'Неожиданный тип изображения'
    else:
        item['result'] = 'доступен'


def redirect(item, start, url, location):
    target = resolve(url, location)
    if not target or len(str(target)) > 2048:
        item['reason'] = 'Некорректный адрес перенаправления'
        return None
    item['target'] = str(target)
    if target.scheme == start.scheme and target.netloc == start.netloc:
        return target
    item.update(result='пропущен', reason='Перенаправление за пределы сайта')


def skip(item, reason):
    item.update(result='пропущен', reason=reason,
                http=None, mime='', response_ms=None)


async def check(crawler, start, item):
    url = resolve(start, item['url'])
    for _ in range(4):
        if not crawler.allowed(str(url)):
            return skip(item, 'robots.txt')
        code, mime, location, ms = await crawler.request(probe, url)
        item.update(http=code, mime=mime, response_ms=ms)
        if not location:
            return classify(item, code, mime)
        if not (url := redirect(item, start, url, location)):
            return
    skip(item, 'Больше трёх перенаправлений')


async def run(crawler, queue, output):
    files = list(queue.files.values())
    items = []
    for item in files[:MAX_FILES]:
        if crawler.stopped:
            break
        total = min(len(files), MAX_FILES)
        await crawler.signal('file', position=len(items)+1, total=total)
        await crawler.check_file(queue.start, item)
        items.append(item)
    output.update(items=items, truncated=len(files) > MAX_FILES,
                  stopped=crawler.stopped)
