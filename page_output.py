'''Вывод в терминал, история CSV и статистика времени ответа.'''

import csv
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from textwrap import shorten

COLUMNS = ('Адрес', 'HTTP', 'Результат', 'Причина', 'Откуда ссылка', 'Куда перенаправляет', 'Заголовок', 'Время ответа, мс', 'Размер HTML, байт', 'Глубина')
STAMP = 'check-%Y-%m-%d_%H-%M-%S_%fZ'


@contextmanager
def csv_report(path):
    if not path:
        yield None
        return
    with open(path, 'x', encoding='utf-8-sig', newline='') as file:
        writer = csv.writer(file, delimiter=';')
        writer.writerow(COLUMNS)
        yield writer


def reports(root, start, limit):
    folder = Path(root) / f'{start.host}-{limit or 'all'}'
    # на одном домене могут быть разные стартовые страницы
    paths = sorted(folder.glob('check-*.csv'))
    matching = [p for p in paths if results(p, True)['Адрес'] == str(start)]
    return folder, matching


def read_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as file:
        yield from csv.DictReader(file, delimiter=';')


def results(path, first=False):
    rows = read_rows(path)
    if first:
        return next(rows, {'Адрес': ''})
    return {r['Адрес']: r['Результат'] for r in rows
            if r['Результат'] != 'пропущена'}


def print_changes(previous, current):
    before, after = results(previous), results(current)
    common = before.keys() & after.keys()
    errors = [u for u in common if before[u] != 'ошибка'
              and after[u] == 'ошибка']
    fixed = [u for u in common if before[u] == 'ошибка'
             and after[u] == 'доступна']
    print(f'Общих адресов: {len(common)}')
    for label, urls in (('Новые ошибки', errors), ('Снова доступны', fixed)):
        print(f'{label}: {len(urls)}')
        for url in sorted(urls):
            print('   ', url)


@contextmanager
def history_report(root, start, limit):
    folder, paths = reports(root, start, limit)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / datetime.now(timezone.utc).strftime(STAMP + '.csv')
    with TemporaryDirectory(dir=folder) as tmp:
        draft = Path(tmp) / 'report.csv'
        yield draft
        draft.rename(path)
    print(f'Отчёт сохранён в {path}')
    if paths:
        print_changes(paths[-1], path)


def local_time(path):
    utc = datetime.strptime(path.stem, STAMP).replace(tzinfo=timezone.utc)
    return utc.astimezone()


def statistics(root, start):
    paths = Path(root).glob('*/check-*.csv')
    samples = (results(p, first=True) for p in paths)
    samples = [row for row in samples if row['Адрес'] == str(start)]
    values = [float(row['Время ответа, мс']) for row in samples
              if row['Результат'] == 'доступна' and row['Время ответа, мс']]
    if not values:
        print('Нет успешных замеров. Сначала проверь сайт.')
        return
    print(f'Успешных замеров: {len(values)} из {len(samples)}')
    print(f'Минимум: {min(values):.2f} мс. Максимум: {max(values):.2f} мс.')
    print(f'Среднее время ответа: {mean(values):.2f} мс')


def print_counts(c):
    print(f'Доступно: {c['доступна']}. Ошибок: {c['ошибка']}.')
    print(f'Перенаправлений: {c['перенаправление']}. '
          f'Пропущено: {c['пропущена']}.')


def row_details(row):
    info = [row['HTTP'], row['Результат'], row['Причина']]
    if row.get('Глубина'):
        info.append('глубина ' + row['Глубина'])
    if row.get('Время ответа, мс'):
        info.append(row['Время ответа, мс'] + ' мс')
    if row.get('Размер HTML, байт'):
        info.append(row['Размер HTML, байт'] + ' Б')
    return ' | '.join(filter(None, info))


def show_row(number, row):
    print(f'[{number}] {row['Адрес']}')
    print('   ', row_details(row))
    if row.get('Заголовок'):
        print('   ', shorten(row['Заголовок'], width=75, placeholder='…'))
    if row.get('Куда перенаправляет'):
        print('    Перенаправление на', row['Куда перенаправляет'])
    if row['Результат'] == 'ошибка' and row.get('Откуда ссылка'):
        print('    Ссылка со страницы', row['Откуда ссылка'])


def show_report(path):
    print(f'Проверка от {local_time(path):%d.%m.%Y %H:%M:%S}')
    counts = Counter()
    for number, row in enumerate(read_rows(path), 1):
        show_row(number, row)
        counts[row['Результат']] += 1
    print(f'Всего адресов: {counts.total()}.')
    print_counts(counts)


def show_slowest(path):
    times = [(float(row['Время ответа, мс']), row['Адрес'])
             for row in read_rows(path) if row['Результат'] == 'доступна'
             and row.get('Время ответа, мс')]
    if not times:
        print('В этой проверке нет успешных замеров.')
        return
    print(f'Самые медленные страницы ({local_time(path):%d.%m.%Y %H:%M:%S})')
    for i, (ms, url) in enumerate(sorted(times, reverse=True)[:5], 1):
        print(f'{i}. {ms:.2f} мс | {url}')


class Report:
    def __init__(self, writer, errors_only, limit):
        self.writer = writer
        self.errors_only = errors_only
        self.limit = limit
        self.counts = Counter()
        self.times = []
        self.total_bytes = 0

    def begin(self, url, depth):
        if not self.errors_only:
            number = self.counts.total() + 1
            progress = f'{number}/{self.limit}' if self.limit else number
            print(f'[{progress}] {url} (глубина {depth})', flush=True)

    def record(self, url, source, page, depth=0):
        self.counts[page.result] += 1
        self.total_bytes += page.size_bytes or 0
        if page.response_ms is not None:
            self.times.append(page.response_ms)
        if self.writer:
            self.write_row(url, source, page, depth)
        if self.errors_only and page.result == 'ошибка':
            print(url)
        if not self.errors_only or page.result == 'ошибка':
            self.show(page, source)

    def write_row(self, url, source, page, depth):
        title = page.title
        if title.startswith(('=', '+', '-', '@')):
            title = '\'' + title
        self.writer.writerow((url, page.code, page.result, page.note, source,
                              page.target, title, page.response_ms,
                              page.size_bytes, depth))

    def show(self, page, source):
        info = [f'{page.code or '—'}  {page.result}', page.note, page.target]
        if page.response_ms is not None:
            info.append(f'{page.response_ms:.2f} мс')
        if page.size_bytes is not None:
            info.append(f'{page.size_bytes} Б')
        print('   ', ' | '.join(filter(None, info)))
        if page.title:
            print('   ', shorten(page.title, width=75, placeholder='…'))
        if page.result == 'ошибка' and source:
            print(f'    Ссылка со страницы {source}')

    def finish(self, pending, elapsed):
        c = self.counts
        print(f'Всего адресов: {c.total()}. В очереди: {pending}.')
        print_counts(c)
        if self.times:
            print(f'Среднее время ответа: {mean(self.times):.2f} мс')
        print(f'Объём HTML: {self.total_bytes} Б. Время: {elapsed:.2f} с')
