"""Терминал и экспорт отчёта в CSV для Excel."""

import csv
import io
from datetime import datetime
from pathlib import Path
from statistics import mean

import storage
from details import HEADERS, change_label

COLUMNS = {
    'url': 'Адрес', 'http': 'HTTP', 'result': 'Результат', 'reason': 'Причина',
    'source': 'Откуда ссылка', 'target': 'Куда перенаправляет',
    'title': 'Заголовок', 'response_ms': 'Время ответа, мс',
    'size_bytes': 'Размер HTML, байт', 'depth': 'Глубина',
    'dns_ms': 'DNS, мс', 'tcp_ms': 'TCP, мс', 'tls_ms': 'TLS, мс',
    'ttfb_ms': 'TTFB, мс', 'download_ms': 'Загрузка, мс',
    'http_version': 'Протокол', 'tls_version': 'Версия TLS',
    'cert_expires': 'Сертификат до (UTC)',
    'text_change': 'Текст', 'previous_id': 'Предыдущая проверка',
    'text_hash': 'SHA-256 текста', 'cache': 'Кеширование',
    **{name: name for name in HEADERS},
    'kind': 'Тип', 'group': 'Группа дубликатов',
}


def safe(value):
    special = ('=', '+', '-', '@')
    if isinstance(value, str) and value.lstrip().startswith(special):
        return "'" + value
    return value


def export(report):
    output = io.StringIO(newline='')
    writer = csv.writer(output, delimiter=';')
    writer.writerow(COLUMNS.values())
    for fields in csv_rows(report):
        writer.writerow(safe(fields.get(k)) for k in COLUMNS)
    return output.getvalue().encode('utf-8-sig')


def csv_rows(report):
    groups = enumerate(report.get('duplicates', []), 1)
    index = {url: n for n, urls in groups for url in urls}
    for page in report['pages']:
        fields = dict(page, text_change=change_label(page), kind='Страница',
                      group=index.get(page['url']))
        fields.update(page.get('headers', {}))
        yield fields
    for item in (report.get('files') or {}).get('items', []):
        yield dict(item, **{'Content-Type': item['mime']})


def write(report, path):
    with Path(path).open('xb') as file:
        file.write(export(report))
    print('Отчёт сохранён в', path)


def local_time(report):
    stamp = datetime.fromisoformat(report['started'])
    return stamp.astimezone().strftime('%d.%m.%Y %H:%M:%S')


def show_page(page):
    print(f"[{page['depth']}] {page['url']}", flush=True)
    print('   ', page['http'] or '—', page['result'], page['reason'])
    if page['title'] or page['target']:
        print('   ', page['title'] or page['target'])
    if page['result'] == 'ошибка' and page['source']:
        print('    Ссылка со страницы', page['source'])
    if page['response_ms'] is not None:
        print('    Ответ', page['response_ms'], 'мс |',
              page['size_bytes'] or 0, 'Б |', page['http_version'])
        print('   ', timings(page))


def timings(page):
    keys = ['dns_ms', 'tcp_ms', 'tls_ms', 'ttfb_ms', 'download_ms']
    return ' | '.join(f"{COLUMNS[k]}: {page[k]}" for k in keys
                      if page[k] is not None)


def findings(report):
    for number, urls in enumerate(report.get('duplicates', []), 1):
        print(f'Одинаковый текст, группа {number}')
        for url in urls:
            print('   ', url)
    for item in (report.get('files') or {}).get('items', []):
        print(item['kind'], item['url'], item['http'] or '—',
              item['result'], item['reason'])
        print('    Ссылка со страницы', item['source'])


def finish(report):
    findings(report)
    print('Изменений текста:', sum(p.get('changed') is True
                                  for p in report['pages']))
    print(f"Проверка №{report['id']} от {local_time(report)}")
    print(f"Всего адресов: {report['total']}. В очереди: {report['pending']}.")
    print(' | '.join(f'{k}: {v}' for k, v in report['counts'].items()))
    values = [p['response_ms'] for p in report['pages']
              if p['result'] == 'доступна' and p['response_ms'] is not None]
    if values:
        print(f"Среднее время ответа: {mean(values):.2f} мс")
    print(f"Время проверки: {report['elapsed_ms'] / 1000:.2f} с")


def show_edits(first, second, url):
    data = storage.text_diff(first, second, url)
    print('Текст изменён', url)
    if not data['available']:
        return print('В старом отчёте нет снимка текста.')
    for group in data['groups']:
        for side, label in [('before', 'Было'), ('after', 'Стало')]:
            words = [part[side] for part in group if part[side]]
            print('   ', label, ' '.join(words) or '—')
    if data['clipped'] or data['more']:
        print('Показана только часть текста.')


def print_changes(diff):
    print('Общих адресов:', diff['common'])
    labels = [('Новые ошибки', 'new_errors'), ('Снова доступны', 'fixed')]
    for name, key in labels:
        print(name, len(diff[key]))
        for url in diff[key]:
            print('   ', url)
    for p in diff['pages']:
        if p.get('changed'):
            show_edits(diff['before'], diff['after'], p['url'])
        if p['slower']:
            print(f"Замедление {p['url']} на {p['delta_ms']} мс")


def show_slowest(report):
    times = [(p['response_ms'], p['url']) for p in report['pages']
             if p['result'] == 'доступна' and p['response_ms'] is not None]
    if not times:
        print('Нет успешных замеров.')
    for i, (ms, url) in enumerate(sorted(times, reverse=True)[:5], 1):
        print(f'{i}. {ms:.2f} мс | {url}')


def statistics(data):
    if not data['total']:
        return print('Нет замеров. Сначала проверь сайт.')
    print(f"Доступность: {data['availability']}% из {data['total']} замеров")
    if data['avg_ms'] is not None:
        print(f"Минимум: {data['min_ms']} мс. Максимум: {data['max_ms']} мс.")
        print(f"Среднее время ответа: {data['avg_ms']} мс")
    print('Замедлений:', len(data['slowdowns']))
    for item in data['outages']:
        end = item['end'] or 'нет данных о восстановлении'
        print(f"Сбой {item['start']} — {end}, оценка {item['seconds']} с")
