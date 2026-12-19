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

    def test_other_date_column_and_whole_static_table(self):
        with self.conn.cursor() as cur:
            cur.execute('CREATE TABLE timetable (id bigint, fetched_date date, line text)')
            cur.execute("INSERT INTO timetable VALUES (1, %s, '1호선'), (2, %s, '2호선')", (DAY, OTHER))
            cur.execute('CREATE TABLE static_timetable (id bigint, line text)')
            cur.execute("INSERT INTO static_timetable VALUES (2, '9호선'), (1, '신분당선')")
        counts = archive_day.archive_day(self.conn, self.root, DAY, tables=('timetable', 'static_timetable'))
        self.assertEqual(counts, {'timetable': 1, 'static_timetable': 2})
        self.assertEqual(self.read('timetable').column('line').to_pylist(), ['1호선'])
        static = pq.read_table(self.root / 'static_timetable' / 'static_timetable.parquet')
        self.assertEqual(static.column('id').to_pylist(), [1, 2])


class FakeS3:
    """boto3 S3 클라이언트 중 upload_s3가 쓰는 부분만 흉내 낸다."""
    class exceptions:
        class ClientError(Exception):
            def __init__(self, code):
                self.response = {'Error': {'Code': code}}

    def __init__(self):
        self.objects, self.uploads = {}, []

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise self.exceptions.ClientError('404')
        return {'Metadata': self.objects[Key]}

    def upload_file(self, filename, bucket, key, ExtraArgs):
        self.uploads.append(key)
        self.objects[key] = ExtraArgs['Metadata']


class UploadS3Tests(unittest.TestCase):
    def setUp(self):
        import upload_s3
        self.upload_s3 = upload_s3
        self.root = Path(tempfile.mkdtemp())
        for rel in ('positions/date=2026-12-18/positions.parquet', 'positions/date=2026-12-17/positions.parquet',
                    'delays/date=2026-12-18/delays.parquet', 'static_timetable/static_timetable.parquet',
                    'delays/date=2026-12-18/.delays.parquet.tmp'):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_bytes(rel.encode())

    def keys(self, paths):
        return sorted(p.relative_to(self.root).as_posix() for p in paths)

    def test_day_selects_that_day_and_static_table(self):
        self.assertEqual(self.keys(self.upload_s3.files_for(self.root, {'2026-12-18'})), [
            'delays/date=2026-12-18/delays.parquet', 'positions/date=2026-12-18/positions.parquet',
            'static_timetable/static_timetable.parquet'])
        self.assertEqual(len(self.upload_s3.files_for(self.root)), 4)

    def test_same_file_is_skipped_and_changed_file_uploaded_again(self):
        s3, paths = FakeS3(), self.upload_s3.files_for(self.root)
        self.assertEqual(self.upload_s3.upload(s3, 'b', self.root, paths)[:2], (4, 0))
        self.assertIn('archive/static_timetable/static_timetable.parquet', s3.uploads)
        self.assertEqual(self.upload_s3.upload(s3, 'b', self.root, paths)[:2], (0, 4))
        (self.root / 'delays/date=2026-12-18/delays.parquet').write_bytes(b'new')
        self.assertEqual(self.upload_s3.upload(s3, 'b', self.root, paths)[:2], (1, 3))

    def test_other_s3_errors_are_not_hidden(self):
        s3 = FakeS3()
        s3.head_object = lambda Bucket, Key: (_ for _ in ()).throw(FakeS3.exceptions.ClientError('403'))
        with self.assertRaises(FakeS3.exceptions.ClientError):
            self.upload_s3.upload(s3, 'b', self.root, self.upload_s3.files_for(self.root))


if __name__ == '__main__':
    unittest.main()
