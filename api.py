"""Локальный интерфейс и REST API. Запуск через python api.py."""

import csv
import io
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response, UploadFile
from fastapi import WebSocket
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

import live
import page_output
import pdf_report
import reports
import service
import storage
from link_crawler import site

WEB = Path(__file__).resolve().parent / 'web'
MAX_FILE = 128 * 1024
app = FastAPI(title='Проверка ссылок', version='2.0')
app.add_middleware(TrustedHostMiddleware,
                   allowed_hosts=['127.0.0.1', 'localhost', 'testserver'])
app.mount('/assets', StaticFiles(directory=WEB), name='assets')


class Target(BaseModel):
    url: str = Field(default=service.START, max_length=2048)


class CheckRequest(Target):
    limit: int = Field(default=10, ge=1, le=200)
    depth: int = Field(default=3, ge=0, le=20)
    sitemap: bool = False
    files: bool = False
    workers: int = Field(default=3, ge=1, le=4)


@app.middleware('http')
async def local_only(request: Request, call_next):
    if request.method in ('POST', 'DELETE', 'PUT', 'PATCH'):
        origin = request.headers.get('origin')
        if origin and origin != str(request.base_url).rstrip('/'):
            return JSONResponse({'detail': 'Неверный источник'}, 403)
    return await call_next(request)


@app.exception_handler(ValueError)
async def invalid(request, error):
    return JSONResponse({'detail': str(error)}, status_code=400)


@app.get('/', include_in_schema=False)
def home():
    headers = {'Cache-Control': 'no-cache'}
    return FileResponse(WEB / 'index.html', headers=headers)


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.get('/checks')
def list_checks(url: str | None = None):
    return {'checks': storage.history(str(site(url)) if url else None)}


@app.get('/checks/{check_id}')
def get_check(check_id: int):
    result = storage.load(check_id)
    if not result:
        raise HTTPException(404, 'Проверка не найдена')
    return result


@app.post('/checks', status_code=201)
async def create_check(data: CheckRequest):
    return await service.check(**data.model_dump())


@app.websocket('/ws/checks')
async def stream_check(socket: WebSocket):
    origin = socket.headers.get('origin')
    expected = 'http://' + socket.headers['host']
    if origin and origin != expected:
        return await socket.close(code=1008)
    await live.handle(socket, CheckRequest)


@app.get('/checks/{check_id}/errors')
def errors(check_id: int):
    report = get_check(check_id)
    items = (report.get('files') or {}).get('items', [])
    pages = report['pages']
    return dict(errors=[p for p in pages if p['result'] == 'ошибка'],
                files=[f for f in items if f['result'] == 'ошибка'])


@app.get('/text-diff')
def text_diff(first: int, second: int, url: str):
    return storage.text_diff(first, second, url)


@app.get('/checks/{check_id}/export')
def export(check_id: int):
    data = page_output.export(get_check(check_id))
    name = f'attachment; filename="check-{check_id}.csv"'
    return Response(data, media_type='text/csv',
                    headers={'Content-Disposition': name})


@app.get('/checks/{check_id}/pdf')
def export_pdf(check_id: int):
    data = pdf_report.generate(get_check(check_id))
    name = f'attachment; filename="check-{check_id}.pdf"'
    return Response(data, media_type='application/pdf',
                    headers={'Content-Disposition': name})


@app.get('/compare')
def compare(first: int, second: int):
    return reports.compare(get_check(first), get_check(second))


@app.get('/statistics')
def statistics(url: str | None = None):
    return {'sites': reports.all_stats(str(site(url)) if url else None)}


@app.get('/sites')
def sites():
    return {'sites': storage.targets()}


@app.post('/sites', status_code=201)
def add_site(data: Target):
    value = str(site(data.url))
    storage.register([value])
    return {'url': value}


@app.delete('/sites/{site_id}')
def remove_site(site_id: int):
    if not storage.disable(site_id):
        raise HTTPException(404, 'Сайт не найден')
    return {'monitored': False}


def input_lines(text, plain):
    lines = [line.strip() for line in text.splitlines()
             if line.strip() and not line.strip().startswith('#')]
    if not lines:
        return []
    if plain:
        return [[line] for line in lines]
    separator = ';' if ';' in lines[0] else ','
    return csv.reader(lines, delimiter=separator, strict=True)


def parse_urls(text, plain=False):
    urls = {}
    for row in input_lines(text, plain):
        value = row[0].strip()
        if not urls and value.lower() in ('url', 'адрес'):
            continue
        urls[str(site(value))] = None
        if len(urls) > 50:
            raise ValueError('В одном файле допускается до 50 сайтов')
    if not urls:
        raise ValueError('Файл не содержит адресов')
    return list(urls)


async def read_file(file):
    suffix = Path(file.filename or '').suffix.lower()
    if suffix not in ('.txt', '.csv'):
        raise HTTPException(415, 'Выбери файл TXT или CSV')
    content = await file.read(MAX_FILE + 1)
    if len(content) > MAX_FILE:
        raise HTTPException(413, 'Размер файла больше 128 КиБ')
    try:
        return parse_urls(content.decode('utf-8-sig'), suffix == '.txt')
    except (UnicodeError, csv.Error):
        raise HTTPException(400, 'Проверь формат и кодировку UTF-8')


@app.post('/import', status_code=201)
async def import_file(file: UploadFile):
    urls = await read_file(file)
    storage.register(urls)
    return {'urls': urls, 'count': len(urls)}


if __name__ == '__main__':
    uvicorn.run(app, host='127.0.0.1', port=8000)
