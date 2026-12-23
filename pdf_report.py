"""Отчёт A4. Встраиваем шрифт с кириллицей, чтобы открыть на другом ПК."""

from io import BytesIO
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from details import change_label
from page_output import local_time

WIDTH, HEIGHT = A4
LEFT, RIGHT = 40, WIDTH - 40
INK, MUTED = '#472C21', '#40576A'
LOCK = Lock()
FONTS = [
    ('/System/Library/Fonts/Supplemental', 'Arial', 'Arial Bold'),
    ('C:/Windows/Fonts', 'arial', 'arialbd'),
    ('/usr/share/fonts/truetype/dejavu', 'DejaVuSans', 'DejaVuSans-Bold'),
    ('/usr/share/fonts/truetype/liberation2', 'LiberationSans-Regular',
     'LiberationSans-Bold'),
]


def fonts():
    if 'ObhodBold' in pdfmetrics.getRegisteredFontNames():
        return
    for root, regular, bold in FONTS:
        pair = [Path(root) / (name + '.ttf') for name in (regular, bold)]
        if all(font.exists() for font in pair):
            for name, file in zip(('Obhod', 'ObhodBold'), pair):
                pdfmetrics.registerFont(TTFont(name, str(file)))
            return
    raise ValueError('Для PDF установи шрифт DejaVu Sans или Arial')


def fit(text, font, size, width):
    line = ' '.join(str(text).split())
    if pdfmetrics.stringWidth(line, font, size) <= width:
        return line
    left, right = 0, len(line)
    while left < right:
        middle = (left + right + 1) // 2
        if pdfmetrics.stringWidth(line[:middle] + '...', font, size) <= width:
            left = middle
        else:
            right = middle - 1
    return line[:left] + '...'


def ms(value):
    return '-' if value is None else f'{value:.1f} мс'


def findings(data):
    for number, urls in enumerate(data.get('duplicates', []), 1):
        for url in urls:
            yield f'Дубликаты · группа {number}', url, 'Одинаковый текст'
    files = data.get('files') or {}
    for item in files.get('items', []):
        code = item['http'] or '—'
        state = item['reason'] or item['result']
        label = f"{item['kind']} · {code} · {state}"
        yield label, item['url'], 'Источник  ' + item['source']


class Report:
    def __init__(self, data):
        self.data = data
        self.buffer = BytesIO()
        self.pdf = Canvas(self.buffer, pagesize=A4, pageCompression=1)
        self.pdf.setTitle(f"Проверка сайта №{data['id']}")
        self.pdf.setAuthor('Обход')

    def text(self, x, y, label, size=10, bold=False, width=None, color=INK):
        font = 'ObhodBold' if bold else 'Obhod'
        line = fit(label, font, size, width or RIGHT - x)
        self.pdf.setFont(font, size)
        self.pdf.setFillColor(color)
        self.pdf.drawString(x, HEIGHT - y, line)

    def rule(self, y):
        self.pdf.setStrokeColor('#BFD8E8')
        self.pdf.line(LEFT, HEIGHT - y, RIGHT, HEIGHT - y)

    def header(self, number):
        self.text(LEFT, 46, 'ОБХОД    /    ОТЧЁТ О ПРОВЕРКЕ', 10, True)
        self.text(438, 46, local_time(self.data), 10, color=MUTED)
        self.rule(61)
        self.text(LEFT, 98, urlsplit(self.data['url']).netloc, 23, True)
        self.text(LEFT, 120, self.data['url'], color=MUTED)
        self.rule(788)
        self.text(LEFT, 810, f"Проверка №{self.data['id']}", 9, color=MUTED)
        self.text(490, 810, f'Стр. {number}', 9, True)

    def counters(self):
        data = self.data
        values = [data['total'], data['counts'].get('доступна', 0),
                  data['counts'].get('ошибка', 0),
                  f"{data['elapsed_ms']/1000:.1f} с"]
        labels = ['Проверено', 'Доступно', 'Ошибки', 'Длительность']
        self.pdf.setFillColor('#CEEAFD')
        self.pdf.roundRect(LEFT, HEIGHT-212, RIGHT-LEFT, 70, 8,
                           fill=1, stroke=0)
        for i, label in enumerate(labels):
            self.text(56+i*127, 165, label, 9, color=MUTED)
            self.text(56+i*127, 195, values[i], 18, True)

    def entry(self, page, i, y):
        self.text(LEFT, y, f'{i:02}', 10, True, color=MUTED)
        self.text(68, y, page['url'], 11, True, width=375)
        self.text(450, y, f"{page['http'] or '-'}  {page['result']}", 10, True)
        note = page['reason'] or page['target'] or page['title'] or '-'
        self.text(68, y+18, note, 10, color=MUTED)
        self.timings(page, y+40)
        status = f"Текст: {change_label(page)}"
        cache = page.get('cache') or 'Нет данных о кеше'
        self.text(68, y+88, f'{status}   /   {cache}', 9, color=MUTED)
        self.rule(y+103)

    def timings(self, page, y):
        names = ['Ответ', 'DNS', 'TCP', 'TLS', 'TTFB', 'Загрузка']
        keys = ['response', 'dns', 'tcp', 'tls', 'ttfb', 'download']
        for i, (name, key) in enumerate(zip(names, keys)):
            x = 68 + i*82
            self.text(x, y, name, 8, color=MUTED)
            self.text(x, y+15, ms(page[key+'_ms']), 9, True, width=76)

    def finding(self, y, label, url, note):
        self.text(LEFT, y, label, 11, True)
        self.text(LEFT, y+17, url)
        self.text(LEFT, y+33, note, 9, color=MUTED)
        self.rule(y+49)

    def appendix(self, number):
        rows = list(findings(self.data))
        for start in range(0, len(rows), 8):
            self.header(number + start//8)
            self.text(LEFT, 158, 'Дубликаты и файлы', 14, True)
            self.rule(175)
            for i, row in enumerate(rows[start:start+8]):
                self.finding(197 + i*74, *row)
            self.pdf.showPage()

    def page_header(self, number):
        self.header(number)
        self.counters()
        self.text(LEFT, 245, 'Результаты по страницам', 14, True)
        self.rule(259)

    def build(self):
        pages = self.data['pages']
        for start in range(0, len(pages), 4):
            self.page_header(start//4+1)
            for n, page in enumerate(pages[start:start+4]):
                self.entry(page, start+n+1, 282+n*130)
            self.pdf.showPage()
        self.appendix((len(pages)+3)//4+1)
        self.pdf.save()
        return self.buffer.getvalue()


def generate(report):
    with LOCK:
        fonts()
        return Report(report).build()
