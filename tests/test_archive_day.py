"""Parquet 보관 작업(pipelines/batch/jobs/archive_day.py) 테스트.

로컬 PostgreSQL(DATABASE_URL)에 임시 스키마를 만들어 실제로 쓰고 읽는다. pyarrow·psycopg2가 없으면 건너뛴다.
"""
from datetime import date
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pipelines' / 'batch' / 'jobs'))

try:
    import psycopg2
    import pyarrow.parquet as pq
    import archive_day  # noqa: E402
except ImportError:          # pragma: no cover - 서버 이미지에는 있다
    psycopg2 = None

DAY, OTHER = date(2026, 12, 18), date(2026, 12, 17)


@unittest.skipUnless(psycopg2 and os.environ.get('DATABASE_URL'), 'pyarrow·psycopg2·DATABASE_URL 필요')
class ArchiveDayTests(unittest.TestCase):
    def setUp(self):
        self.schema = f'archive_test_{os.getpid()}'
        self.conn = psycopg2.connect(os.environ['DATABASE_URL'])
        with self.conn, self.conn.cursor() as cur:
            cur.execute(f'CREATE SCHEMA {self.schema}')
            cur.execute(f'SET search_path TO {self.schema}')
            cur.execute('CREATE TABLE positions (id bigint, date_kst date, observed_at timestamptz, '
                        'line text, payload_json jsonb)')
            cur.execute('CREATE TABLE delays (arrival_id text, date_kst date, delay_seconds double precision)')
            cur.execute("INSERT INTO positions VALUES (1, %s, '2026-12-18 08:00:15+09', '2호선', '{\"trainNo\": \"2001\"}'), "
                        "(2, %s, NULL, '9호선', NULL)", (DAY, DAY))
            cur.execute("INSERT INTO delays VALUES ('a1', %s, 42.5)", (DAY,))
        self.conn.autocommit = False
        with self.conn.cursor() as cur:
            cur.execute(f'SET search_path TO {self.schema}')
        self.root = Path(tempfile.mkdtemp())

    def tearDown(self):
        self.conn.rollback()
        self.conn.autocommit = True
        with self.conn.cursor() as cur:
            cur.execute(f'DROP SCHEMA {self.schema} CASCADE')
        self.conn.close()

    def read(self, table, day=DAY):
        return pq.read_table(self.root / table / f'date={day.isoformat()}' / f'{table}.parquet')

    def test_writes_one_file_per_table_and_day(self):
        counts = archive_day.archive_day(self.conn, self.root, DAY, tables=('positions', 'delays'))
        self.assertEqual(counts, {'positions': 2, 'delays': 1})
        table = self.read('positions')
        self.assertEqual(str(table.schema.field('id').type), 'int64')
        rows = table.to_pylist()
        self.assertEqual(rows[0]['date_kst'], '2026-12-18')
        self.assertTrue(rows[0]['observed_at'].startswith('2026-12-18T08:00:15'))
        self.assertEqual(rows[0]['payload_json'], '{"trainNo":"2001"}')
        self.assertIsNone(rows[1]['observed_at'])
        self.assertEqual(self.read('delays').to_pylist(), [dict(arrival_id='a1', date_kst='2026-12-18', delay_seconds=42.5)])
        self.assertEqual(sorted(p.name for p in (self.root / 'positions' / 'date=2026-12-18').iterdir()), ['positions.parquet'])

    def test_rerun_replaces_the_day_without_duplicates(self):
        archive_day.archive_day(self.conn, self.root, DAY, tables=('positions',))
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO positions VALUES (3, %s, NULL, '1호선', NULL)", (DAY,))
        archive_day.archive_day(self.conn, self.root, DAY, tables=('positions',))
        self.assertEqual(self.read('positions').column('id').to_pylist(), [1, 2, 3])

    def test_day_missing_from_db_keeps_existing_archive(self):
        folder = self.root / 'positions' / f'date={OTHER.isoformat()}'
        folder.mkdir(parents=True)
        (folder / 'positions.parquet').write_bytes(b'old archive')
        self.assertEqual(archive_day.archive_day(self.conn, self.root, OTHER, tables=('positions',)), {'positions': 0})
        self.assertEqual((folder / 'positions.parquet').read_bytes(), b'old archive')


if __name__ == '__main__':
    unittest.main()
