"""일 배치 작업: 그날의 원본·처리 결과를 Parquet으로 보관한다 (PostgreSQL → data/archive).

Airflow DAG(yeoyu_daily)가 평일 21:00 delay_stats 다음에 실행한다. 직접 실행(여러 날짜 가능):
  python pipelines/batch/jobs/archive_day.py --date 2026-12-17 2026-12-18

- 저장 위치: <archive>/<표>/date=YYYY-MM-DD/<표>.parquet  (운행일 기준, 11/12~12/08 기존 보관본과 같은 구조)
  <archive>는 YEOYU_ARCHIVE 환경 변수, 없으면 저장소의 data/archive.
- 대상: 수집·처리 결과(positions, arrival_samples, arrivals, delays: date_kst)와, 나중에 다시 계산할 때 필요한
  시간표·통계(timetable·kric_timetable: fetched_date, delay_stats: stat_date).
  static_timetable(표준데이터 시간표)은 날짜별 표가 아니라서 <archive>/static_timetable/static_timetable.parquet에 통째로 쓴다.
- 보관한 파일은 upload_s3.py가 S3에 올린다 (DAG의 다음 단계).
- 다시 실행해도 결과가 같다: 임시 파일에 다 쓴 뒤 이름을 바꿔 그 날짜 파일을 통째로 덮어쓴다 (중복 없음).
  중간에 실패하면 이전 파일이 그대로 남는다.
- DB에 그날 행이 없으면 아무것도 쓰지 않는다. DB에서 지운 옛 날짜의 기존 보관본을 0행으로 덮어쓰지 않기 위해서다.
- 쓴 뒤 파일의 행 수가 DB 행 수와 같은지 확인하고, 다르면 실패한다.
- 형식: 날짜·시각은 ISO 문자열, JSON은 문자열 (기존 보관본과 같다). 압축 zstd.
"""
import argparse
from datetime import date
import json
import os
from pathlib import Path

# 표 → 날짜 열 (None = 날짜별이 아니라 통째로 한 파일)
TABLES = {
    'positions': 'date_kst', 'arrival_samples': 'date_kst', 'arrivals': 'date_kst', 'delays': 'date_kst',
    'timetable': 'fetched_date', 'kric_timetable': 'fetched_date', 'delay_stats': 'stat_date',
    'static_timetable': None, 'delay_stats_minute': 'stat_date',
}
BATCH_ROWS = 50_000          # 위치 기록은 payload_json이 커서 한 번에 다 읽지 않고 나눠 쓴다
DEFAULT_ROOT = Path(__file__).resolve().parents[3] / 'data' / 'archive'


def arrow_type(pa, data_type):
    """PostgreSQL 열 형식 → Parquet 열 형식. 날짜·시각·JSON은 문자열로 둔다."""
    if data_type in ('bigint', 'integer', 'smallint'):
        return pa.int64()
    if data_type in ('double precision', 'real', 'numeric'):
        return pa.float64()
    if data_type == 'boolean':
        return pa.bool_()
    return pa.string()


def as_text(value):
    if value is None or isinstance(value, str):
        return value
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def columns(conn, table):
    with conn.cursor() as cur:
        cur.execute('SELECT column_name, data_type FROM information_schema.columns '
                    'WHERE table_schema = current_schema() AND table_name = %s ORDER BY ordinal_position', (table,))
        return cur.fetchall()


def archive_table(conn, root, table, day, column='date_kst'):
    """한 표의 하루치(column=None이면 표 전체)를 보관한다. 쓴 행 수를 돌려준다 (DB에 없으면 0, 파일은 건드리지 않음)."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    cols = columns(conn, table)
    schema = pa.schema([(name, arrow_type(pa, kind)) for name, kind in cols])
    text = [arrow_type(pa, kind) == pa.string() for _, kind in cols]
    where, params = (f'WHERE {column} = %s', (day,)) if column else ('', ())
    with conn.cursor() as cur:
        cur.execute(f'SELECT count(*) FROM {table} {where}', params)
        expected = cur.fetchone()[0]
    if expected == 0:
        return 0
    folder = Path(root) / table / (f'date={day.isoformat()}' if column else '')
    folder.mkdir(parents=True, exist_ok=True)
    final, temp = folder / f'{table}.parquet', folder / f'.{table}.parquet.tmp'
    order = ', '.join(name for name, _ in cols[:1])
    written = 0
    try:
        with pq.ParquetWriter(temp, schema, compression='zstd') as writer, \
                conn.cursor(name=f'archive_{table}') as cur:          # 서버 쪽 커서: 나눠서 받는다
            cur.itersize = BATCH_ROWS
            cur.execute(f'SELECT * FROM {table} {where} ORDER BY {order}', params)
            while True:
                rows = cur.fetchmany(BATCH_ROWS)
                if not rows:
                    break
                data = [[as_text(r[i]) if text[i] else r[i] for r in rows] for i in range(len(cols))]
                writer.write_table(pa.Table.from_arrays(
                    [pa.array(values, type=field.type) for values, field in zip(data, schema)], schema=schema))
                written += len(rows)
        actual = pq.ParquetFile(temp).metadata.num_rows
        if not written == actual == expected:
            raise RuntimeError(f'{table} {day}: DB {expected}행, 쓴 행 {written}, 파일 {actual}')
        os.replace(temp, final)                     # 같은 날짜 파일을 한 번에 바꾼다
    finally:
        if temp.exists():
            temp.unlink()
    return written


def archive_day(conn, root, day, tables=TABLES):
    with conn.cursor() as cur:
        cur.execute("SET TIME ZONE 'Asia/Seoul'")    # 시각을 기존 보관본처럼 한국 시간(+09:00)으로 쓴다
        # 서버 쪽 커서는 기본으로 '첫 행을 빨리' 주는 계획을 골라, 날짜 색인 대신 표 전체를 기본 키 순서로 훑는다
        # (arrival_samples 하루에 30분 이상, 12/19). 전체를 빨리 읽는 계획 = 날짜 색인 + 정렬로 바꾼다.
        cur.execute('SET cursor_tuple_fraction = 1')
    return {table: archive_table(conn, root, table, day, TABLES.get(table, 'date_kst')) for table in tables}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--date', required=True, nargs='+', help='운행일 YYYY-MM-DD (여러 개 가능)')
    parser.add_argument('--root', default=os.environ.get('YEOYU_ARCHIVE', str(DEFAULT_ROOT)))
    args = parser.parse_args()

    import psycopg2
    conn = psycopg2.connect(os.environ['DATABASE_URL'])
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            # 병렬 조회는 컨테이너 /dev/shm(64MB)을 넘겨 실패한 적이 있다 (12/19 stream-api).
            cur.execute('SET max_parallel_workers_per_gather = 0')
        for value in args.date:
            day = date.fromisoformat(value)
            counts = archive_day(conn, args.root, day)
            print(f'archive date={day} ' + ' '.join(f'{t}={n}' for t, n in counts.items()), flush=True)
    finally:
        conn.close()


if __name__ == '__main__':
    main()
