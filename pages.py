'''Без аргументов открывается меню. Команды с аргументами подходят для cron.'''

import sys
from argparse import ArgumentParser
from contextlib import nullcontext
from pathlib import Path
from time import perf_counter

import httpx

import link_crawler as crawler
import page_output as output
from page_parser import resolve

START = httpx.URL('https://education.yandex.ru/')
HISTORY = Path(__file__).resolve().parent / 'data' / 'checks'
MENU = '''
1. Проверить сайт
2. Посмотреть историю
3. Сравнить проверки
4. Статистика времени ответа
5. Топ-5 самых медленных страниц
6. Выход'''


def crawl(client, limit=None, *, start=START, csv_path=None,
          errors_only=False, depth=None):
    started = perf_counter()
    rules, delay = crawler.read_rules(client, start)
    with output.csv_report(csv_path) as writer:
        report = output.Report(writer, errors_only, limit)
        pending = crawler.walk(client, start, rules, delay, report, depth)
    report.finish(pending, perf_counter() - started)
    return report.counts


def argument_parser():
    parser = ArgumentParser(description='Проверка внутренних ссылок')
    parser.add_argument('url', nargs='?', default=str(START))
    parser.add_argument('--limit', type=int, help='максимум адресов')
    parser.add_argument('--depth', type=int, help='глубина от старта')
    parser.add_argument('--errors-only', action='store_true',
                        help='вывести ошибки и сводку')
    parser.add_argument('--stats', action='store_true',
                        help='статистика времени ответа из истории')
    add_output_options(parser)
    return parser


def add_output_options(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--csv', help='новый файл CSV')
    group.add_argument('--history', type=Path, help='папка истории')


def parse_args(parser):
    args = parser.parse_args()
    validate_options(parser, args)
    args.url = resolve(httpx.URL(), args.url)
    if not args.url:
        parser.error('Укажи адрес с http:// или https://.')
    return args


def validate_options(parser, args):
    if args.limit is not None and args.limit < 1:
        parser.error('Лимит должен быть больше нуля.')
    if args.depth is not None and args.depth < 0:
        parser.error('Глубина не может быть отрицательной.')
    if args.stats and (args.csv or args.limit or args.errors_only
                       or args.depth is not None):
        parser.error('Для --stats укажи только сайт и папку --history.')


def run_check(start, limit, history=None, csv=None,
              errors_only=False, depth=None):
    report = nullcontext(csv)
    if history:
        report = output.history_report(history, start, limit)
    headers = {'User-Agent': crawler.BOT}
    with httpx.Client(headers=headers, timeout=20) as client:
        with report as path:
            crawl(client, limit, start=start, csv_path=path,
                  errors_only=errors_only, depth=depth)
    if csv:
        print(f'Отчёт сохранён в {csv}')


def compare_checks(paths):
    if len(paths) < 2:
        print('Для сравнения нужно две проверки.')
        return
    pair = input('Номера двух проверок через пробел: ').split()
    if len(pair) != 2 or not all(n.isdecimal() for n in pair):
        raise ValueError('Введи два номера, например 1 2.')
    a, b = map(int, pair)
    if not 1 <= a < b <= len(paths):
        raise ValueError('Укажи две проверки от более ранней к более поздней.')
    output.print_changes(paths[a - 1], paths[b - 1])


def select_check(paths):
    number = input('Номер проверки [enter - последняя]: ').strip()
    if not number:
        return paths[-1]
    if not number.isdecimal() or not 1 <= int(number) <= len(paths):
        raise ValueError('Выбери номер проверки из списка.')
    return paths[int(number) - 1]


def show_history(paths, choice):
    if not paths:
        print('Нет проверок с таким адресом и лимитом.')
        return
    for i, path in enumerate(paths, 1):
        print(i, output.local_time(path).strftime('%d.%m.%Y %H:%M:%S'))
    if choice == '3':
        return compare_checks(paths)
    path = select_check(paths)
    if choice == '5':
        return output.show_slowest(path)
    output.show_report(path)


def ask_depth():
    answer = input('Глубина [3, 0 - только стартовая страница]: ').strip()
    if answer and not answer.isdecimal():
        raise ValueError('Введи целое число от 0 и выше.')
    return int(answer or '3')


def menu_action(choice):
    start = resolve(httpx.URL(), input(f'Сайт [{START}]: ') or str(START))
    if not start:
        raise ValueError('Нужен адрес с http:// или https://.')
    if choice == '4':
        return output.statistics(HISTORY, start)
    limit = int(input('Лимит страниц [10, для cron 1]: ') or '10')
    if limit < 1:
        raise ValueError('Лимит должен быть положительным.')
    if choice == '1':
        return run_check(start, limit, HISTORY, depth=ask_depth())
    show_history(output.reports(HISTORY, start, limit)[1], choice)


def menu():
    while True:
        print(MENU)
        choice = input('Выберите действие: ').strip()
        if choice == '6':
            return
        try:
            if choice not in ('1', '2', '3', '4', '5'):
                raise ValueError('Введи число от 1 до 6!!!!')
            menu_action(choice)
        except (ValueError, OSError, httpx.HTTPError) as error:
            print('Ошибка:', error)


def main():
    if len(sys.argv) == 1:
        return menu()
    args = parse_args(argument_parser())
    if args.stats:
        return output.statistics(args.history or HISTORY, args.url)
    run_check(args.url, args.limit, args.history, args.csv,
              args.errors_only, depth=args.depth)


if __name__ == '__main__':
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print('\nРабота завершена!!!!!')
    except (OSError, ValueError, httpx.HTTPError) as error:
        sys.exit(f'Ошибка: {error}')
