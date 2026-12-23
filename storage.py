"""SQLite для консоли, расписания и API. Проверка сохраняется целиком."""

import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from details import changed
from text_changes import diff, duplicates

DB = Path(__file__).resolve().parent / 'data' / 'monitor.sqlite3'
SCHEMA = """
CREATE TABLE IF NOT EXISTS sites (
    id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE,
    monitored INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id),
    started TEXT NOT NULL, "limit" INTEGER, depth INTEGER, workers INTEGER,
    elapsed_ms REAL, total INTEGER, pending INTEGER, counts TEXT,
    origin TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS history ON checks(site_id, started);
CREATE TABLE IF NOT EXISTS pages (
    check_id INTEGER NOT NULL REFERENCES checks(id), position INTEGER,
    url TEXT, source TEXT, target TEXT, depth INTEGER, result TEXT,
    reason TEXT, http INTEGER, title TEXT, size_bytes INTEGER,
    response_ms REAL, dns_ms REAL, tcp_ms REAL, tls_ms REAL,
    ttfb_ms REAL, download_ms REAL, http_version TEXT, tls_version TEXT,
    cert_expires TEXT, PRIMARY KEY(check_id, position)
);
CREATE TABLE IF NOT EXISTS extra (
    check_id INTEGER NOT NULL REFERENCES checks(id), position INTEGER,
    metadata TEXT NOT NULL, PRIMARY KEY(check_id, position)
);
CREATE TABLE IF NOT EXISTS maps (
    check_id INTEGER PRIMARY KEY REFERENCES checks(id), summary TEXT
);
CREATE TABLE IF NOT EXISTS snapshots (
    check_id INTEGER NOT NULL REFERENCES checks(id), position INTEGER,
    content BLOB NOT NULL, clipped INTEGER NOT NULL,
    PRIMARY KEY(check_id, position)
);
CREATE TABLE IF NOT EXISTS files (
    check_id INTEGER PRIMARY KEY REFERENCES checks(id), summary TEXT
);
CREATE INDEX IF NOT EXISTS by_page ON pages(url, check_id DESC);
"""
SELECT = """SELECT c.*, s.url FROM checks c JOIN sites s ON c.site_id=s.id"""
INSERT_PAGE = """
INSERT INTO pages VALUES (
    :check_id, :position, :url, :source, :target, :depth, :result,
    :reason, :http, :title, :size_bytes, :response_ms, :dns_ms,
    :tcp_ms, :tls_ms, :ttfb_ms, :download_ms, :http_version,
    :tls_version, :cert_expires
)
"""


@contextmanager
def connection():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DB, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        db.executescript(SCHEMA)
        with db:
            yield db


def register(urls):
    with connection() as db:
        db.executemany("""
            INSERT INTO sites(url, monitored) VALUES (?, 1)
            ON CONFLICT(url) DO UPDATE SET monitored=1
        """, [(url,) for url in urls])


def disable(site_id):
    with connection() as db:
        return db.execute('UPDATE sites SET monitored=0 WHERE id=?',
                          (site_id,)).rowcount


def targets():
    with connection() as db:
        rows = db.execute('SELECT id,url FROM sites WHERE monitored=1')
        return [dict(row) for row in rows]


def save(report):
    with connection() as db:
        db.execute('INSERT OR IGNORE INTO sites(url) VALUES (:url)', report)
        values = dict(report, counts=json.dumps(report['counts']))
        cursor = db.execute("""
            INSERT INTO checks
            SELECT NULL, id, :started, :limit, :depth, :workers, :elapsed_ms,
                   :total, :pending, :counts, :origin FROM sites WHERE url=:url
        """, values)
        db.executemany(INSERT_PAGE, page_rows(report, cursor.lastrowid))
        return save_details(db, report, cursor.lastrowid)


def previous(db, check_id, url):
    return db.execute("""
        SELECT e.check_id, e.metadata FROM pages p
        JOIN extra e USING(check_id, position)
        WHERE p.url=? AND p.check_id<? AND p.result='доступна'
        ORDER BY p.check_id DESC LIMIT 1
    """, (url, check_id)).fetchone()


def save_details(db, report, check_id):
    for i, p in enumerate(report['pages']):
        save_page(db, check_id, i, p)
    report['duplicates'] = duplicates(report['pages'])
    db.execute('INSERT INTO files VALUES (?,?)',
               (check_id, json.dumps(report.get('files'))))
    db.execute('INSERT INTO maps VALUES (?,?)',
               (check_id, json.dumps(report.get('sitemap'))))
    return check_id


def save_page(db, check_id, i, page):
    sample = page.pop('_snapshot', None)
    if sample:
        db.execute('INSERT INTO snapshots VALUES (?,?,?,?)',
                   (check_id, i, *sample))
    last = previous(db, check_id, page['url']) if page['text_hash'] else None
    if last:
        old = json.loads(last[1])
        page.update(previous_id=last[0], changed=changed(old, page))
    fields = ['headers', 'cache', 'text_hash', 'previous_id', 'changed']
    data = json.dumps({k: page[k] for k in fields}, ensure_ascii=False)
    db.execute('INSERT INTO extra VALUES (?,?,?)', (check_id, i, data))


def text_diff(first, second, url):
    if first == second:
        raise ValueError('Выбери две разные проверки')
    sql = '''
        SELECT content, clipped FROM pages JOIN snapshots
        USING(check_id, position) WHERE check_id=? AND url=?
    '''
    with connection() as db:
        left = db.execute(sql, (first, url)).fetchone()
        right = db.execute(sql, (second, url)).fetchone()
    return diff(left, right)


def page_rows(report, check_id):
    for i, p in enumerate(report['pages']):
        yield dict(p, position=i, check_id=check_id)


def summary(row):
    item = dict(row)
    item.pop('site_id')
    item['counts'] = json.loads(item['counts'])
    return item


def history(url=None, limit=None):
    where = ' WHERE (? IS NULL OR s.url=?) AND (? IS NULL OR c."limit"=?)'
    query = SELECT + where + ' ORDER BY c.started DESC, c.id DESC'
    with connection() as db:
        rows = db.execute(query, (url, url, limit, limit))
        return [summary(row) for row in rows]


def load(check_id):
    with connection() as db:
        check = db.execute(SELECT + ' WHERE c.id=?', (check_id,)).fetchone()
        if check is None:
            return None
        sql = 'SELECT * FROM pages WHERE check_id=? ORDER BY position'
        pages = [dict(p) for p in db.execute(sql, (check_id,))]
        for page in pages:
            del page['check_id'], page['position']
        return with_details(db, check_id, dict(summary(check), pages=pages))


def with_details(db, check_id, report):
    sql = 'SELECT position, metadata FROM extra WHERE check_id=?'
    for position, metadata in db.execute(sql, (check_id,)):
        report['pages'][position].update(json.loads(metadata))
    sql = 'SELECT summary FROM maps WHERE check_id=?'
    row = db.execute(sql, (check_id,)).fetchone()
    report['sitemap'] = json.loads(row[0]) if row else None
    sql = 'SELECT summary FROM files WHERE check_id=?'
    row = db.execute(sql, (check_id,)).fetchone()
    report['files'] = json.loads(row[0]) if row else None
    report['duplicates'] = duplicates(report['pages'])
    return report


def samples(url=None):
    with connection() as db:
        rows = db.execute("""
            SELECT c.id, s.url, c.started, p.result, p.response_ms
            FROM checks c JOIN sites s ON c.site_id=s.id
            JOIN pages p ON p.check_id=c.id AND p.position=0
            WHERE (? IS NULL OR s.url=?) ORDER BY c.started, c.id
        """, (url, url))
        return [dict(row) for row in rows]
