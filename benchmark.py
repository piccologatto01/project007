"""Контролируемый эксперимент, без сети и записи в историю."""

import asyncio
from time import perf_counter
from unittest.mock import patch

import httpx

from link_crawler import site, walk


async def fixture(request):
    if request.url.path == '/robots.txt':
        return httpx.Response(404)
    await asyncio.sleep(0.15)
    html = ''.join(f'<a href="/{n}">{n}</a>' for n in range(6))
    return httpx.Response(200, html=html)


async def measure(workers):
    start = perf_counter()
    adapter = httpx.MockTransport(fixture)
    url = site('https://example.org/')
    with patch('link_crawler.interval', return_value=0.02):
        pages, _ = await walk(url, 7, 1, workers, adapter=adapter)
    duration = perf_counter() - start
    print(f'Параллельность {workers}, страниц {len(pages)}, {duration:.3f} с')
    return [page['url'] for page in pages], duration


async def main():
    print('Модель сайта, задержка ответа 150 мс, интервал 20 мс.')
    urls, first = await measure(1)
    other, second = await measure(3)
    assert len(urls) == 7 and urls == other
    print(f'Ускорение в этом опыте: {first / second:.2f} раза')


if __name__ == '__main__':
    asyncio.run(main())
