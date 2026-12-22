'''REST API для проверки ссылок'''

from collections import Counter
import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
import link_crawler as crawler
from page_parser import resolve


START = httpx.URL('https://education.yandex.ru/')
CHECKS = []
app = FastAPI(title='Our site link checker API')


class CheckRequest(BaseModel):
    url: str = str(START)
    limit: int = Field(default=10, ge=1)
    depth: int = Field(default=3, ge=0)


class ApiReport:
    def __init__(self, limit):
        self.limit = limit
        self.counts = Counter()
        self.pages = []

    def begin(self, url, depth):
        pass

    def record(self, url, source, page, depth=0):
        self.counts[page.result] += 1
        self.pages.append({
            'url': str(url),
            'http': page.code,
            'result': page.result,
            'reason': page.note,
            'source': str(source) if source else '',
            'target': page.target,
            'title': page.title,
            'response_ms': page.response_ms,
            'size_bytes': page.size_bytes,
            'depth': depth,
        })


def run_check(data):
    start = resolve(httpx.URL(), data.url)
    if not start:
        raise ValueError('Укажи полный адрес с http:// или https://')

    headers = {'User-Agent': crawler.BOT}
    report = ApiReport(data.limit)
    with httpx.Client(headers=headers, timeout=20) as client:
        rules, delay = crawler.read_rules(client, start)
        pending = crawler.walk(client, start, rules, delay, report, data.depth)

    result = {
        'url': str(start),
        'limit': data.limit,
        'depth': data.depth,
        'total': len(report.pages),
        'pending': pending,
        'counts': dict(report.counts),
        'pages': report.pages,
    }
    CHECKS.append(result)
    result['id'] = len(CHECKS)
    return result


def summary(check):
    return {
        'id': check['id'],
        'url': check['url'],
        'limit': check['limit'],
        'depth': check['depth'],
        'total': check['total'],
        'counts': check['counts'],
    }


@app.get('/')
def home():
    return {
        'name': 'site-link-checker API',
        'docs': '/docs',
        'endpoints': ['/health', '/checks', '/checks/{id}'],
    }


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.get('/checks')
def list_checks():
    return {'checks': [summary(check) for check in CHECKS]}


@app.get('/checks/{check_id}')
def get_check(check_id: int):
    if check_id < 1 or check_id > len(CHECKS):
        raise HTTPException(status_code=404, detail='Проверка не найдена!!!!!!!')
    return CHECKS[check_id - 1]


@app.post('/checks', status_code=201)
def create_check(data: CheckRequest):
    try:
        return run_check(data)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except (httpx.HTTPError, OSError) as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


if __name__ == '__main__':
    uvicorn.run(app, host='127.0.0.1', port=8000)
