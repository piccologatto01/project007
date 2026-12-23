"""Снимки текста, группировка дубликатов и сравнение по словам."""

import zlib
from collections import defaultdict
from difflib import SequenceMatcher
from itertools import islice

from details import fingerprint

MAX_TEXT = 64_000
MAX_GROUPS = 20
EMPTY = fingerprint('')


def snapshot(text):
    sample = text[:MAX_TEXT].encode('utf-8')
    return zlib.compress(sample), len(text) > MAX_TEXT


def duplicates(pages):
    groups = defaultdict(list)
    for page in pages:
        digest = page.get('text_hash')
        if page['result'] == 'доступна' and digest and digest != EMPTY:
            groups[digest].append(page['url'])
    return [urls for urls in groups.values() if len(urls) > 1]


def fragment(words):
    text = ' '.join(words)
    if len(text) <= 400:
        return text
    return text[:200] + ' […] ' + text[-200:]


def excerpt(group, old, new):
    parts = []
    for tag, a, b, c, d in group:
        parts.append(dict(edited=tag != 'equal',
                          before=fragment(old[a:b]),
                          after=fragment(new[c:d])))
    return parts


def diff(left, right):
    if left is None or right is None:
        return dict(available=False, groups=[])
    a, b = [zlib.decompress(row[0]).decode('utf-8').split()
            for row in (left, right)]
    matcher = SequenceMatcher(None, a, b)
    groups = list(islice(matcher.get_grouped_opcodes(5), MAX_GROUPS + 1))
    return dict(available=True, clipped=bool(left[1] or right[1]),
                more=len(groups) > MAX_GROUPS,
                groups=[excerpt(g, a, b) for g in groups[:MAX_GROUPS]])
