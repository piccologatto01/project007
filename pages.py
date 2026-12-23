"""Консольный интерфейс и запуск из cron."""

import asyncio
import sys
from argparse import ArgumentParser
from datetime import datetime
from pathlib import Path
from sqlite3 import Error

import page_output as output
import reports
import service
import storage
from link_crawler import site

MENU = """
1. Проверить сайт
2. Посмотреть историю
3. Сравнить проверки
4. Статистика времени ответа
5. Топ-5 самых медленных страниц
6. Выход"""


def argument_parser():
    parser = ArgumentParser(description='Проверка внутренних ссылок')
    parser.add_argument('url', nargs='?', default=service.START)
    parser.add_argument('--limit', type=int, help='максимум адресов')
    parser.add_argument('--depth', type=int, help='глубина от старта')
    parser.add_argument('--workers', type=int, choices=range(1, 5), default=3)
    parser.add_argument('--errors-only', action='store_true')
    parser.add_argument('--stats', action='store_true')
    parser.add_argument('--monitor', action='store_true', help='сайты из базы')
    output_options(parser)
    return parser


def output_options(parser):
    parser.add_argument('--sitemap', action='store_true', help='читать карту')
    parser.add_argument('--files', action='store_true',
                        help='проверить до 10 файлов и изображений')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--csv', type=Path)
    group.add_argument('--history', type=Path, help='дополнительная папка CSV')


def csv_path(check, root):
    folder = root / f"{site(check['url']).host}-{check['limit'] or 'all'}"
    folder.mkdir(exist_ok=True, parents=True)
    stamp = datetime.fromisoformat(check['started'])
    return folder / stamp.strftime('check-%Y-%m-%d_%H-%M-%S_%fZ.csv')


def run(url, limit, depth, workers=3, errors=False, csv=None, history=None,
        sitemap=False, files=False):
    def notify(page):
        if not errors or page['result'] == 'ошибка':
            output.show_page(page)
    job = service.check(url, limit, depth, workers, 'cli', notify,
                        sitemap, files=files)
    check = asyncio.run(job)
    output.finish(check)
    if csv or history:
        output.write(check, csv or csv_path(check, history))
    compare_previous(check, limit)


def compare_previous(check, limit):
    previous = storage.history(check['url'], limit)
    ids = [c['id'] for c in previous]
    index = ids.index(check['id']) + 1
    if index < len(previous):
        old = storage.load(ids[index])
        output.print_changes(reports.compare(old, check))


def monitor():
    targets = storage.targets()
    if not targets:
        print('Сначала добавь сайты в разделе «Мониторинг».')
    for target in targets:
        check = asyncio.run(service.check(target['url'], 1, 0, 1, 'cron'))
        print(check['started'], target['url'], check['counts'])
        log_events(check)


def log_events(check):
    data = reports.all_stats(check['url'])[0]
    slow = data['slowdowns']
    if slow and slow[-1]['check_id'] == check['id']:
        print('Замедление', slow[-1])
    if data['outages'] and data['outages'][-1]['ongoing']:
        print('Сбой с', data['outages'][-1]['start'])


def choose(items, compare):
    for i, entry in enumerate(items, 1):
        print(i, output.local_time(entry), entry['origin'])
    prompt = 'Два номера через пробел: ' if compare else 'Номер [последняя]: '
    numbers = input(prompt).split() or [str(len(items))]
    if len(numbers) != (2 if compare else 1):
        raise ValueError('Проверь количество номеров.')
    if any(not n.isdecimal() or not 1 <= int(n) <= len(items)
           for n in numbers):
        raise ValueError('Выбери номер из списка.')
    return [storage.load(items[int(n)-1]['id']) for n in numbers]


def show_history(url, limit, choice):
    items = storage.history(url, limit)[::-1]
    if not items:
        return print('Нет проверок с таким адресом и лимитом.')
    selected = choose(items, choice == '3')
    if choice == '3':
        return output.print_changes(reports.compare(*selected))
    if choice == '5':
        return output.show_slowest(selected[0])
    for page in selected[0]['pages']:
        output.show_page(page)
    output.finish(selected[0])


def validate(limit, depth):
    if limit is not None and limit <= 0:
        raise ValueError('Лимит должен быть положительным.')
    if depth is not None and depth < 0:
        raise ValueError('Глубина не может быть отрицательной.')


def menu_action(choice):
    value = input(f'Сайт [{service.START}]: ') or service.START
    url = str(site(value))
    if choice == '4':
        return output.statistics(reports.all_stats(url)[0])
    limit = int(input('Лимит страниц [10, для cron 1]: ') or '10')
    validate(limit, None)
    if choice != '1':
        return show_history(url, limit, choice)
    depth = int(input('Глубина [3, 0 — только старт]: ') or '3')
    validate(limit, depth)
    run(url, limit, depth, history=storage.DB.parent / 'checks')


def menu():
    while True:
        print(MENU)
        choice = input('Выберите действие: ').strip()
        if choice == '6':
            return
        try:
            if choice not in ('1', '2', '3', '4', '5'):
                raise ValueError('Введи число от 1 до 6.')
            menu_action(choice)
        except (ValueError, OSError, Error) as error:
            print('Ошибка:', error)


def main():
    if len(sys.argv) == 1:
        return menu()
    args = argument_parser().parse_args()
    if args.monitor:
        return monitor()
    url = str(site(args.url))
    if args.stats:
        return output.statistics(reports.all_stats(url)[0])
    validate(args.limit, args.depth)
    run(url, args.limit, args.depth, args.workers, args.errors_only,
        args.csv, args.history, args.sitemap, args.files)


if __name__ == '__main__':
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print('Работа завершена.')
    except (OSError, ValueError, Error) as error:
        sys.exit(f'Ошибка: {error}')
