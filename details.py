"""Дополнительные поля отчёта и интерпретация заголовков ответа."""

from hashlib import sha256

HEADERS = ('Content-Type', 'Content-Encoding', 'Content-Length',
           'Cache-Control', 'ETag', 'Last-Modified')


def cache_info(headers):
    flags = headers.get('Cache-Control', '').lower().split(',')
    flags = [flag.strip() for flag in flags]
    if 'no-store' in flags:
        return 'Хранение запрещено'
    if 'no-cache' in flags:
        return 'Проверка у сервера перед использованием'
    age = next((x[8:] for x in flags if x.startswith('max-age=')), '')
    if age.isdecimal():
        return 'Срок свежести ' + age + ' с'
    tag = headers.get('ETag') or headers.get('Last-Modified')
    return 'Возможна условная проверка' if tag else 'Срок не указан'


def read_headers(response, page):
    page['http_version'] = response.http_version
    source = response.headers
    headers = {k: source[k] for k in HEADERS if k in source}
    page.update(headers=headers, cache=cache_info(headers))


def fingerprint(text):
    return sha256(text.encode('utf-8')).hexdigest()


def changed(a, b):
    if a.get('text_hash') and b.get('text_hash'):
        return a['text_hash'] != b['text_hash']
    return None


def change_label(page):
    if not page.get('text_hash'):
        return 'Нет данных'
    if page.get('changed') is None:
        return 'Первый замер'
    return 'Изменён' if page['changed'] else 'Без изменений'
