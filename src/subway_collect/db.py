"""PostgreSQL 연결. 기존 코드가 쓰던 sqlite3 연결과 같은 모양으로 감싼다.

- `db.execute(sql, params)`: `?` 자리표시자를 그대로 쓸 수 있다 (`%s`로 바꿔 보냄).
- `with db:` 블록 = 한 트랜잭션. 블록 밖의 문장은 바로 확정(autocommit)된다.
- 행은 `row['컬럼']`과 `row[0]` 둘 다 된다 (sqlite3.Row와 같음).
- 시각(timestamptz)·날짜(date)는 ISO 문자열, jsonb는 JSON 문자열로 돌려준다.
  기존 코드가 문자열을 받아 source_time()/json.loads()로 처리하므로 그대로 동작한다.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import os
from pathlib import Path
import re

import psycopg
from psycopg.types.datetime import DateLoader, TimestamptzLoader
from psycopg.types.numeric import NumericLoader

KST_NAME = 'Asia/Seoul'


class Row(tuple):
    """튜플이면서 이름으로도 꺼낼 수 있는 행."""
    __slots__ = ()
    _names: tuple = ()

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                return tuple.__getitem__(self, self._names.index(key))
            except ValueError:
                raise IndexError(f'No column {key}') from None
        return tuple.__getitem__(self, key)

    def keys(self):
        return list(self._names)

    def get(self, key, default=None):
        return self[key] if key in self._names else default


_ROW_TYPES = {}


def row_factory(cursor):
    names = tuple(d.name for d in cursor.description or ())
    kind = _ROW_TYPES.get(names)
    if kind is None:
        kind = _ROW_TYPES[names] = type('Row', (Row,), {'__slots__': (), '_names': names})
    return kind


class IsoTimestamptz(TimestamptzLoader):
    def load(self, data):
        value = super().load(data)
        return value.isoformat() if isinstance(value, datetime) else value


class IsoDate(DateLoader):
    def load(self, data):
        value = super().load(data)
        return value.isoformat() if value is not None else None


class Number(NumericLoader):
    """sum()·avg()가 돌려주는 numeric을 int/float로. 기존 코드는 Decimal을 모른다."""
    def load(self, data):
        value = super().load(data)
        if isinstance(value, Decimal):
            return int(value) if value == value.to_integral_value() else float(value)
        return value


class Text(psycopg.adapt.Loader):
    def load(self, data):
        return bytes(data).decode('utf-8')


def _translate(sql):
    # sqlite 문법의 ? 를 psycopg의 %s 로. 리터럴 % 는 %% 로 지킨다.
    return re.sub(r'\?', '%s', sql.replace('%', '%%'))


class Cursor:
    def __init__(self, cursor):
        self._cursor = cursor

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def description(self):
        return self._cursor.description

    def fetchone(self):
        return self._cursor.fetchone() if self._cursor.description else None

    def fetchall(self):
        return self._cursor.fetchall() if self._cursor.description else []

    def fetchmany(self, size):
        return self._cursor.fetchmany(size) if self._cursor.description else []

    def __iter__(self):
        return iter(self.fetchall())


class Database:
    def __init__(self, dsn, schema=None):
        self.conn = psycopg.connect(dsn, autocommit=True, row_factory=row_factory)
        for oid_name, loader in (('timestamptz', IsoTimestamptz), ('date', IsoDate), ('numeric', Number),
                                 ('jsonb', Text), ('json', Text)):
            self.conn.adapters.register_loader(oid_name, loader)
        self.conn.execute(f"SET TIME ZONE '{KST_NAME}'")
        if schema:
            self.conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
            self.conn.execute(f'SET search_path TO "{schema}", public')
        self._transactions = []

    def execute(self, sql, params=()):
        return Cursor(self.conn.execute(_translate(sql), tuple(params) if params else None))

    @property
    def in_transaction(self):
        return self.conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE

    def executemany(self, sql, rows):
        rows = [tuple(r) for r in rows]
        if not rows:
            return
        with self.conn.cursor() as cursor:
            cursor.executemany(_translate(sql), rows)

    def executescript(self, script):
        self.conn.execute(script)

    def __enter__(self):
        transaction = self.conn.transaction()
        transaction.__enter__()
        self._transactions.append(transaction)
        return self

    def __exit__(self, *exc):
        return self._transactions.pop().__exit__(*exc)

    def close(self):
        self.conn.close()


def database_url(root=None):
    """DATABASE_URL 환경변수, 없으면 프로젝트 폴더의 .env 에서 읽는다."""
    if os.environ.get('DATABASE_URL'):
        return os.environ['DATABASE_URL']
    for folder in filter(None, (Path(root) if root else None, Path(__file__).resolve().parents[2])):
        env = folder / '.env'
        if env.exists():
            for line in env.read_text(encoding='utf-8').splitlines():
                key, _, value = line.partition('=')
                if key.strip() == 'DATABASE_URL':
                    return value.strip().strip('"\'')
    raise RuntimeError('DATABASE_URL이 없습니다. 서버의 .env에 DATABASE_URL=postgresql://... 을 넣으세요.')


def connect(root=None):
    """테스트에서는 SUBWAY_TEST_SCHEMA_PER_ROOT=1 이면 폴더마다 별도 스키마를 써서 서로 섞이지 않게 한다."""
    schema = None
    if root is not None and os.environ.get('SUBWAY_TEST_SCHEMA_PER_ROOT'):
        import hashlib
        schema = 't_' + hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:20]
    return Database(database_url(root), schema)
