"""Статистика стартовых страниц и сравнение общих адресов."""

from collections import defaultdict
from datetime import datetime
from statistics import mean

import storage
from details import changed


def available(page):
    return page['result'] in ('доступна', 'перенаправление')


def incident(first, last, ongoing=False):
    delta = datetime.fromisoformat(last) - datetime.fromisoformat(first)
    return dict(start=first, end=None if ongoing else last,
                observed_until=last, seconds=round(delta.total_seconds()),
                ongoing=ongoing)


def outages(records):
    result, start = [], None
    for entry in records:
        if entry['result'] == 'ошибка' and start is None:
            start = entry['started']
        elif available(entry) and start is not None:
            result.append(incident(start, entry['started']))
            start = None
    if start is not None:
        result.append(incident(start, records[-1]['started'], True))
    return result


def slower(a, b):
    return b - a >= 200 and b >= 1.5 * a


def slowdowns(valid):
    changes = []
    for left, right in zip(valid, valid[1:]):
        a, b = left['response_ms'], right['response_ms']
        if slower(a, b):
            changes.append(dict(before=a, after=b, at=right['started'],
                                check_id=right['id']))
    return changes


def statistics(url, records):
    rows = [r for r in records if r['result'] != 'пропущена']
    ok = [r for r in rows if available(r)]
    valid = [r for r in ok if r['response_ms'] is not None]
    values = [r['response_ms'] for r in valid]
    percent = round(100 * len(ok) / len(rows), 2) if rows else None
    return dict(url=url, total=len(rows), successful=len(ok),
                availability=percent, last=records[-1] if records else None,
                slowdowns=slowdowns(valid), outages=outages(rows),
                min_ms=min(values, default=None),
                max_ms=max(values, default=None),
                avg_ms=round(mean(values), 2) if values else None)


def all_stats(url=None):
    groups = defaultdict(list)
    for row in storage.samples(url):
        groups[row['url']].append(row)
    if url:
        groups.setdefault(url, [])
    return [statistics(name, entries) for name, entries in groups.items()]


def indexed(check):
    return {p['url']: p for p in check['pages'] if p['result'] != 'пропущена'}


def difference(url, left, right):
    a, b = left['response_ms'], right['response_ms']
    timed = available(left) and available(right) and None not in (a, b)
    return dict(url=url, before=left['result'], after=right['result'],
                before_ms=a, after_ms=b,
                delta_ms=round(b - a, 2) if timed else None,
                slower=timed and slower(a, b), changed=changed(left, right))


def compare(first, second):
    if first['url'] != second['url'] or first['id'] == second['id']:
        raise ValueError('Выбери две разные проверки одного адреса')
    old, new = sorted([first, second], key=lambda c: (c['started'], c['id']))
    a, b = indexed(old), indexed(new)
    changes = [difference(u, a[u], b[u]) for u in a if u in b]
    failed = [c['url'] for c in changes if c['before'] != 'ошибка'
              and c['after'] == 'ошибка']
    fixed = [c['url'] for c in changes if c['before'] == 'ошибка'
             and c['after'] == 'доступна']
    return dict(before=old['id'], after=new['id'], common=len(changes),
                new_errors=failed, fixed=fixed, pages=changes)
