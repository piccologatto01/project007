"""Один способ запустить и сохранить проверку из любого интерфейса."""

import asyncio
from collections import Counter
from datetime import datetime, timezone
from time import perf_counter
from weakref import WeakValueDictionary

import link_crawler
import storage
from network import elapsed

START = 'https://education.yandex.ru/'
locks = WeakValueDictionary()


async def check(url, limit=10, depth=3, workers=3, origin='api', notify=None,
                sitemap=False, flow=None, files=False):
    start = link_crawler.site(url)
    async with locks.setdefault(start.host, asyncio.Lock()):
        stamp, timer = datetime.now(timezone.utc).isoformat(), perf_counter()
        options = dict(flow=flow, maps={} if sitemap else None,
                       files={} if files else None)
        result = await link_crawler.walk(start, limit, depth, workers,
                                         notify, **options)
        data = report(start, stamp, *result, elapsed(timer))
        data.update(limit=limit, depth=depth, workers=workers, origin=origin)
        return await save(data, **options)


async def save(data, flow, maps, files):
    data.update(sitemap=maps, files=files)
    if flow:
        await flow.ready.wait()
        flow.saving = True
        await flow.send('saving')
    data['id'] = await asyncio.to_thread(storage.save, data)
    return data


def report(start, stamp, pages, pending, duration):
    counts = Counter(p['result'] for p in pages)
    return dict(url=str(start), started=stamp, elapsed_ms=duration,
                total=len(pages), pending=pending,
                counts=dict(counts), pages=pages)
