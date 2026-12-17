'''Извлечение заголовка и ссылок из HTML'''

from html.parser import HTMLParser
import httpx


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.base = None
        self.title = ''
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        # <base> задаёт начало для относительных ссылок <a href="...">.
        if tag == 'title' and not self.title:
            self.in_title = True
        if tag in ('a', 'base'):
            href = dict(attrs).get('href')
            if tag == 'a' and href:
                self.links.append(href)
            elif tag == 'base' and self.base is None:
                self.base = href

    def handle_endtag(self, tag):
        if tag == 'title':
            self.in_title = False

    def handle_data(self, data):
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


def parse_html(url, html):
    parser = PageParser()
    parser.feed(html)
    parser.close()
    base = resolve(url, parser.base) if parser.base else url
    links = tuple(resolve(base or url, href) for href in parser.links)
    title = ' '.join(parser.title.split())
    return ''.join(c for c in title if c.isprintable()), links
