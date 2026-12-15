"""SQLite(data/subway.sqlite3) → PostgreSQL 이전. 수집기를 멈춘 상태에서 한 번 실행한다.

무엇을 옮기나
  - positions(15초 위치 원본)·arrival_samples(도착정보 검증 샘플, 가장 큰 표):
    최근 --keep-days일(기본 7일)만 PostgreSQL로. 그 이전 날짜는
    data/archive/<표>/date=YYYY-MM-DD/<표>.parquet 로 저장 (Spark가 읽는 보관용).
  - 그 밖의 모든 표: 전부 PostgreSQL로.
  - positions·arrivals·requests·gaps의 SQLite 순번(rowid/id)은 PostgreSQL id로 그대로 옮긴다.
    그래서 Kafka 전달기와 지연 처리기가 기억하는 "어디까지 읽었나"(checkpoints)도 그대로 맞는다.
  - 옮기면서 새 도착 규칙(2026-12-15)을 과거 전체에 적용한다:
    예전 규칙으로 버려진 도착(left_censored)을 SQLite의 전체 위치 기록으로 다시 판정하고,
    다 옮긴 뒤 모든 날짜의 지연을 새 규칙(출발역 제외 등)으로 다시 계산한다.

다시 실행해도 안전하다: 이미 행이 있는 표는 건너뛴다(--replace 로 지우고 다시 옮길 수 있음).
Parquet은 이미 있는 날짜를 건너뛴다. 원본 SQLite는 읽기만 하고 바꾸지 않는다.

실행 (서버, 프로젝트 폴더에서):
  .venv-kafka/bin/python scripts/migrate_sqlite_to_postgres.py            # 무엇을 옮길지 미리 보기
  .venv-kafka/bin/python scripts/migrate_sqlite_to_postgres.py --run      # 실제로 옮기기
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from subway_collect.db import connect  # noqa: E402
from subway_collect.derive import arrival_quality  # noqa: E402

# 순서: delays가 arrivals를 참조하므로 arrivals 먼저.
TABLES = ['checkpoints', 'requests', 'gaps', 'reference_files', 'reference_rows', 'boarding_volume',
          'congestion', 'notices', 'timetable', 'static_timetable', 'kric_timetable',
          'arrival_samples', 'positions', 'arrivals', 'delays']
KEEP_ROWID = {'positions', 'arrivals'}           # SQLite rowid → PostgreSQL id
ARCHIVED = ('positions', 'arrival_samples')      # 최근 며칠만 PostgreSQL, 나머지는 Parquet
NULL_IF_EMPTY = {'timestamp with time zone', 'date', 'integer', 'bigint', 'double precision', 'jsonb', 'numeric'}
BATCH = 20_000


def pg_columns(pg, table):
    rows = pg.execute("SELECT column_name, data_type FROM information_schema.columns "
                      "WHERE table_schema = current_schema() AND table_name=? ORDER BY ordinal_position", (table,)).fetchall()
    return {name: kind for name, kind in rows}


def sqlite_columns(src, table):
    return [r[1] for r in src.execute(f'PRAGMA table_info({table})')]


def clean(value, kind):
    if isinstance(value, str) and value == '' and kind in NULL_IF_EMPTY:
        return None
    if isinstance(value, bytes):
        return value.decode('utf-8', 'replace')
    return value


def copy_rows(pg, table, columns, kinds, rows):
    """COPY로 빠르게 넣는다. rows는 columns 순서의 튜플."""
    count = 0
    with pg.conn.cursor() as cursor:
        with cursor.copy(f"COPY {table} ({','.join(columns)}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row([clean(v, kinds[c]) for c, v in zip(columns, row)])
                count += 1
    return count


def plan(src, pg, keep_days):
    dates = [r[0] for r in src.execute('SELECT DISTINCT date_kst FROM positions ORDER BY 1')]
    last = date.fromisoformat(dates[-1]) if dates else date.today()
    cutoff = (last - timedelta(days=keep_days - 1)).isoformat()
    old = {t: [r[0] for r in src.execute(f'SELECT DISTINCT date_kst FROM {t} WHERE date_kst<? ORDER BY 1', (cutoff,))]
           for t in ARCHIVED}
    return cutoff, old, [d for d in dates if d >= cutoff]


def reclassified(src, columns, rows, counts):
    """예전 규칙의 left_censored 도착을 새 규칙으로 다시 판정한다 (SQLite에는 전체 위치 기록이 있다)."""
    at = {name: i for i, name in enumerate(columns)}
    for row in rows:
        if row[at['quality']] == 'left_censored':
            previous = src.execute(
                'SELECT observed_at FROM positions WHERE date_kst=? AND line=? AND train_no=? AND observed_at<? '
                'AND direction=? AND observed_at IS NOT NULL ORDER BY observed_at DESC LIMIT 1',
                tuple(row[at[c]] for c in ('date_kst', 'line', 'train_no', 'observed_at', 'direction'))).fetchone()
            gap = None
            if previous:
                from subway_collect.config import source_time
                gap = (source_time(row[at['observed_at']]) - source_time(previous[0])).total_seconds()
            quality = arrival_quality(gap)
            counts[quality] = counts.get(quality, 0) + 1
            row = row[:at['quality']] + (quality,) + row[at['quality'] + 1:]
        yield row


def migrate_table(src, pg, table, where='', params=(), replace=False):
    kinds = pg_columns(pg, table)
    if not kinds:
        print(f'  {table}: PostgreSQL에 표가 없음 → 건너뜀')
        return 0
    existing = pg.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
    if existing and not replace:
        print(f'  {table}: 이미 {existing:,}행 있음 → 건너뜀 (--replace 로 다시)')
        return existing
    if existing:
        pg.execute(f'TRUNCATE {table} CASCADE')
    source = sqlite_columns(src, table)
    columns = [c for c in source if c in kinds]
    dropped = sorted(set(source) - set(kinds))
    select = ','.join(f'{table}.{c}' for c in columns)
    if table in KEEP_ROWID:
        select, columns = f'{table}.rowid,' + select, ['id'] + columns
    if table == 'arrivals' and 'destination' in kinds:
        # 종착역은 위치 원본에만 있었다. 위치를 Parquet으로 보내기 전에 도착 행에 붙여 둔다.
        select += ",json_extract(p.payload_json,'$.statnTnm')"
        columns = columns + ['destination']
        table_from = 'arrivals LEFT JOIN positions p ON p.event_id=arrivals.position_event_id'
    else:
        table_from = table
    started, total = time.monotonic(), 0
    cursor = src.execute(f'SELECT {select} FROM {table_from} {where}', params)
    counts = {}
    with pg:  # 표 하나 = 트랜잭션 하나. 중간에 실패하면 그 표는 비어 있는 상태로 돌아간다.
        while batch := cursor.fetchmany(BATCH):
            if table == 'arrivals':
                batch = list(reclassified(src, columns, batch, counts))
            total += copy_rows(pg, table, columns, kinds, batch)
            if total >= 500_000 and total % 500_000 < BATCH:
                print(f'    {table}: {total:,}행...', flush=True)
    note = f' (SQLite에만 있던 칸 {dropped} 은 옮기지 않음)' if dropped else ''
    print(f'  {table}: {total:,}행 ({time.monotonic()-started:.0f}초){note}', flush=True)
    if counts:
        print(f'    예전 규칙으로 버려졌던 도착 다시 판정: {counts}  (event_observation = 이제 사용)', flush=True)
    return total


def archive(src, table, dates):
    import pyarrow as pa
    import pyarrow.parquet as pq
    columns = ['rowid'] + sqlite_columns(src, table)
    schema = pa.schema([(c, pa.int64() if c == 'rowid' else pa.string()) for c in columns])
    for day in dates:
        folder = ROOT / 'data' / 'archive' / table / f'date={day}'
        target = folder / f'{table}.parquet'
        if target.exists():
            print(f'  {day}: 이미 있음 → 건너뜀')
            continue
        folder.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix('.parquet.tmp')
        total = 0
        cursor = src.execute(f"SELECT {','.join(columns)} FROM {table} WHERE date_kst=? ORDER BY rowid", (day,))
        with pq.ParquetWriter(temp, schema, compression='zstd') as writer:
            while batch := cursor.fetchmany(100_000):
                data = list(zip(*batch))
                arrays = [pa.array(data[0], pa.int64())] + [
                    pa.array([None if v is None else str(v) for v in col], pa.string()) for col in data[1:]]
                writer.write_table(pa.Table.from_arrays(arrays, schema=schema))
                total += len(batch)
        temp.replace(target)
        print(f'  {table} {day}: {total:,}행 → {target.relative_to(ROOT)} ({target.stat().st_size/1e6:.0f}MB)', flush=True)


def reset_sequences(pg):
    for table in ('positions', 'arrivals', 'requests', 'gaps'):
        pg.execute(f"SELECT setval(pg_get_serial_sequence('{table}','id'), "
                   f"greatest((SELECT coalesce(max(id),0) FROM {table}),1))")


def rematch_all(pg):
    """모든 날짜의 지연을 새 규칙으로 다시 계산한다."""
    from subway_collect.config import Config
    from subway_collect.derive import match_delays
    from subway_collect.storage import Store
    store, config = Store(ROOT, initialize=False), Config.load(root=ROOT)
    dates = [r[0] for r in pg.execute('SELECT DISTINCT date_kst FROM arrivals ORDER BY 1')]
    for day in dates:
        started = time.monotonic()
        match_delays(store, day, config)
        matched = pg.execute("SELECT count(*) FILTER (WHERE match_status='matched_observation_interval'), count(*) "
                             "FROM delays WHERE date_kst=?", (day,)).fetchone()
        print(f'  {day}: 지연 계산 {matched[0]:,} / 도착 {matched[1]:,} ({time.monotonic()-started:.0f}초)', flush=True)
    store.close()


def verify(src, pg, cutoff):
    print('\n== 확인: SQLite와 PostgreSQL 행 수 비교 ==')
    ok = True
    for table in TABLES:
        if not pg_columns(pg, table):
            continue
        where, params = ('WHERE date_kst>=?', (cutoff,)) if table in ARCHIVED else ('', ())
        a = src.execute(f'SELECT count(*) FROM {table} {where}', params).fetchone()[0]
        b = pg.execute(f'SELECT count(*) FROM {table} {where}', params).fetchone()[0]
        mark = '✅' if a == b else '❌'
        ok &= a == b
        print(f'  {mark} {table:18} SQLite {a:>12,}   PostgreSQL {b:>12,}')
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--sqlite', type=Path, default=ROOT / 'data' / 'subway.sqlite3')
    parser.add_argument('--keep-days', type=int, default=7, help='PostgreSQL에 남길 최근 위치 일수 (기본 7)')
    parser.add_argument('--run', action='store_true', help='실제로 옮긴다. 없으면 미리 보기만.')
    parser.add_argument('--replace', action='store_true', help='이미 행이 있는 표도 지우고 다시 옮긴다.')
    parser.add_argument('--skip-archive', action='store_true', help='오래된 위치의 Parquet 저장을 건너뛴다.')
    parser.add_argument('--skip-rematch', action='store_true', help='옮긴 뒤 지연 재계산을 건너뛴다.')
    args = parser.parse_args()

    if not args.sqlite.exists():
        raise SystemExit(f'{args.sqlite} 가 없습니다.')
    src = sqlite3.connect(f'{args.sqlite.resolve().as_uri()}?mode=ro', uri=True)
    pg = connect(ROOT)
    pg.executescript((ROOT / 'sql' / 'postgres' / 'schema.sql').read_text(encoding='utf-8'))
    cutoff, old, recent = plan(src, pg, args.keep_days)

    print(f'위치(positions)·도착정보 샘플(arrival_samples): {len(recent)}일({cutoff} 이후)은 PostgreSQL로, '
          f'그 이전 {len(old["positions"])}일은 Parquet 보관으로. 아래는 PostgreSQL로 갈 행 수:')
    for table in TABLES:
        if table in ARCHIVED:
            n = src.execute(f'SELECT count(*) FROM {table} WHERE date_kst>=?', (cutoff,)).fetchone()[0]
        else:
            n = src.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
        print(f'  {table:18} {n:>12,}행')
    if not args.run:
        print('\n미리 보기입니다. 실제로 옮기려면 --run 을 붙이세요. (수집기를 먼저 멈추세요)')
        return 0

    started = time.monotonic()
    print('\n== PostgreSQL로 옮기는 중 ==')
    for table in TABLES:
        if table in ARCHIVED:
            migrate_table(src, pg, table, f'WHERE date_kst>=? ORDER BY {table}.rowid', (cutoff,), args.replace)
        else:
            migrate_table(src, pg, table, f'ORDER BY {table}.rowid' if table in KEEP_ROWID else '', (), args.replace)
    reset_sequences(pg)
    pg.execute('ANALYZE')
    if not args.skip_archive:
        print('\n== 오래된 위치·도착정보 샘플 → Parquet ==')
        for table in ARCHIVED:
            archive(src, table, old[table])
    ok = verify(src, pg, cutoff)
    if not args.skip_rematch:
        print('\n== 새 규칙으로 모든 날짜 지연 다시 계산 ==')
        rematch_all(pg)
    print(f'\n끝 ({(time.monotonic()-started)/60:.0f}분). ' + ('모두 일치합니다.' if ok else '❌ 표시된 표를 확인하세요.'))
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
