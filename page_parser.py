"""Извлечение текста, ссылок и адресов файлов из HTML."""

from html.parser import HTMLParser

import httpx

from details import fingerprint
from text_changes import snapshot

SKIP = {'script', 'style', 'template', 'noscript'}
IMAGES = ('.jpg', '.jpeg', '.png', '.gif', '.svg', '.webp', '.avif',
          '.bmp', '.ico', '.tif', '.tiff')
FILES = IMAGES + ('.pdf', '.zip', '.rar', '.7z', '.gz', '.tar', '.mp4',
                  '.mp3', '.doc', '.docx', '.ppt', '.pptx', '.xls', '.xlsx',
                  '.odt', '.ods', '.csv', '.txt', '.rtf', '.epub', '.webm')


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.files = []
        self.parts = []
        self.excluded = 0
        self.base = None
        self.title = ''
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            self.excluded += 1
        if self.excluded:
            return
        if tag == 'title' and not self.title:
            self.in_title = True
        if tag in ('a', 'base', 'img', 'source'):
            self.addresses(tag, dict(attrs))

    def addresses(self, tag, attrs):
        href = attrs.get('href')
        if tag == 'base' and self.base is None:
            self.base = href
        if tag == 'a' and href:
            path = href.partition('#')[0].partition('?')[0].lower()
            if 'download' in attrs or path.endswith(FILES):
                self.files.append((href, False))
            else:
                self.links.append(href)
        if tag in ('img', 'source'):
            self.images(tag, attrs)

    def images(self, tag, attrs):
        if tag == 'img':
            for key in ('src', 'data-src'):
                if attrs.get(key):
                    self.files.append((attrs[key], True))
        choices = attrs.get('srcset') or ''
        if 'data:' not in choices.lower():
            for choice in choices.split(','):
                if choice.strip():
                    self.files.append((choice.split()[0], True))

    def handle_endtag(self, tag):
        if tag in SKIP:
            self.excluded = max(0, self.excluded - 1)
        if tag == 'title':
            self.in_title = False

    def handle_data(self, data):
        if not self.excluded:
            self.parts.append(data)
        if self.in_title:
            self.title += data


def resolve(base, href):
    # Разные #якоря ведут на одну страницу
    try:
        url = base.join(href.strip()).copy_with(fragment=None)
    except (httpx.InvalidURL, ValueError):
        return None
    if url.scheme in ('http', 'https') and url.host and not url.userinfo:
        return url


def internal_file(start, link):
    return (link and start.scheme == link.scheme
            and start.netloc == link.netloc
            and len(str(link)) <= 2048)


def file_links(parser, start, base, links):
    for raw, image in parser.files:
        if not raw.strip() or raw.lstrip().startswith(('#', 'data:')):
            continue
        link = resolve(base, raw)
        if internal_file(start, link):
            yield str(link), file_kind(link, image)
    for link in links:
        if internal_file(start, link) and link.path.lower().endswith(FILES):
            yield str(link), file_kind(link, False)


def file_kind(link, image):
    if image or link.path.lower().endswith(IMAGES):
        return 'Изображение'
    return 'Файл'


def parse_html(url, html):
    parser = PageParser()
    parser.feed(html)
    parser.close()
    base = resolve(url, parser.base) if parser.base else url
    links = tuple(resolve(base or url, href) for href in parser.links)
    title = ' '.join(parser.title.split())
    title = ''.join(c for c in title if c.isprintable())[:500]
    text = ' '.join(' '.join(parser.parts).split())
    files = file_links(parser, url, base or url, links)
    return dict(title=title, text_hash=fingerprint(text), result='доступна',
                _snapshot=snapshot(text), _files=files), links
