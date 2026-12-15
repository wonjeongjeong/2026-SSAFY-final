from __future__ import annotations

import csv
import gzip
import hashlib
import json
from pathlib import Path
import uuid

from .config import DAYS, KST
from .db import connect


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def identity(value):
    return hashlib.sha256(dumps(value).encode('utf-8')).hexdigest()


class Store:
    def __init__(self, root, *, initialize=True, check_same_thread=True):
        # 데이터는 PostgreSQL(DATABASE_URL)에 있다. data/ 폴더는 원문 JSON(raw)과 내보내기 파일용으로만 쓴다.
        self.root = Path(root)
        self.data = self.root / 'data'
        self.data.mkdir(exist_ok=True, parents=True)
        self.db = connect(self.root)
        if not initialize:
            return
        schema = Path(__file__).resolve().parents[2] / 'sql' / 'postgres' / 'schema.sql'
        self.db.executescript(schema.read_text(encoding='utf-8'))

    def close(self):
        self.db.close()

    def get(self, key):
        row = self.db.execute('SELECT value FROM checkpoints WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key, value):
        with self.db:
            self.db.execute('INSERT INTO checkpoints VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, dumps(value)))

    def insert(self, table, values):
        columns = ','.join(values)
        marks = ','.join('?' for _ in values)
        return self.db.execute(f'INSERT INTO {table} ({columns}) VALUES ({marks}) ON CONFLICT DO NOTHING',
                               tuple(values.values())).rowcount

    def begin_request(self, provider, dataset, target, current, budget):
        date = current.astimezone(KST).date().isoformat()
        with self.db:
            # 수집기 여러 작업자와 웹이 동시에 세고 예약해도 한도를 넘지 않게, 공급자별로 줄을 세운다.
            self.db.execute('SELECT pg_advisory_xact_lock(hashtext(?))', (provider,))
            count = self.db.execute('SELECT count(*) FROM requests WHERE date_kst=? AND provider=?', (date, provider)).fetchone()[0]
            if count >= budget:
                return None
            return self.db.execute('INSERT INTO requests(started_at,date_kst,dow,provider,dataset,target) '
                                   'VALUES (?,?,?,?,?,?) RETURNING id',
                                   (current.isoformat(), date, DAYS[current.weekday()], provider, dataset, target)).fetchone()[0]

    def finish(self, request_id, outcome, status=None, rows=None, raw=None, error=None):
        with self.db:
            self.db.execute('UPDATE requests SET outcome=?,http_status=?,row_count=?,raw_path=?,error_code=? WHERE id=?',
                            (outcome, status, rows, raw, error, request_id))

    def raw(self, dataset, current, payload):
        folder = self.data / 'raw' / f'date={current:%Y-%m-%d}' / f'dow={DAYS[current.weekday()]}' / dataset
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'{current:%H%M%S_%f}_{uuid.uuid4().hex[:8]}.json.gz'
        with gzip.open(path, 'wt', encoding='utf-8') as f:
            f.write(dumps(payload))
        return str(path.relative_to(self.root))

    def gap(self, dataset, target, end, reason, start=None):
        with self.db:
            self.db.execute('INSERT INTO gaps(dataset,target,start_at,end_at,reason) VALUES (?,?,?,?,?)',
                            (dataset, target, start, end.isoformat(), reason))

    def export(self, date, include_positions=True):
        from datetime import date as Date
        dow = DAYS[Date.fromisoformat(date).weekday()]
        folder = self.data / 'exports' / f'dow={dow}' / f'date={date}'
        folder.mkdir(parents=True, exist_ok=True)
        tables = ('positions', 'arrivals', 'delays', 'arrival_samples', 'notices', 'timetable', 'requests')
        for table in tables if include_positions else tables[1:]:
            column = 'date_kst' if table in ('positions', 'arrivals', 'delays', 'arrival_samples', 'requests') else 'fetched_date'
            cursor = self.db.execute(f'SELECT * FROM {table} WHERE {column}=?', (date,))
            path = folder / f'{table}.csv'
            temp = path.with_suffix(f'.{uuid.uuid4().hex}.tmp')
            with temp.open('w', encoding='utf-8-sig', newline='') as f:
                writer = csv.writer(f)
                writer.writerow([d[0] for d in cursor.description])
                writer.writerows(cursor)
            temp.replace(path)
        return folder
