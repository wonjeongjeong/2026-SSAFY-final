"""Spark 작업: 지연(delays) → delay_stats (노선·역·방향·요일·시간대별 평균·P50·P90·P95).

Airflow DAG(yeoyu_daily)가 평일 21:00에 실행한다. 직접 실행:
  spark-submit --master 'local[2]' --driver-memory 1g --jars /opt/spark-jars/postgresql.jar \
      pipelines/batch/jobs/delay_stats.py --date 2026-12-17

- 입력: stat_date를 마지막 날로 하는 최근 30일 delays 중 짝짓기에 성공한 것(matched_observation_interval).
  방향·시간대·지연 범위는 지금 스트림 API의 30일 평균(src/subway_collect/stream_state.py)과 같은 기준을 쓴다.
  그래야 추천 코드가 그 평균 대신 이 표를 읽어도 같은 키로 찾을 수 있다.
- 출력: 같은 stat_date 행을 지우고 다시 넣는다. 여러 번 실행해도 결과가 같다.
- 기간: 7일·30일 두 가지. 요일: MON..FRI 각각 + 평일 전체(WEEKDAY).
- 백분위는 정확값(Spark percentile, PostgreSQL percentile_cont와 같은 선형 보간)이다.
"""
import argparse
from datetime import date, timedelta
import os
from urllib.parse import unquote, urlsplit

WINDOWS = (7, 30)
WEEKDAYS = ('MON', 'TUE', 'WED', 'THU', 'FRI')
MIN_SAMPLES = 2                # 스트림 API의 30일 평균과 같은 기준. 표본 수를 함께 저장하므로 쓰는 쪽이 더 엄격하게 거를 수 있다.
DELAY_RANGE = (-120, 1200)     # 이보다 크면 다른 회차와 잘못 짝지어졌을 수 있다 (README 6.3, 11-27 결정)
DIRECTION = "COALESCE(t.direction, NULLIF(s.direction, '*'), a.direction)"


def jdbc_options(database_url):
    """postgresql://user:pw@host:port/db → Spark JDBC 옵션."""
    u = urlsplit(database_url)
    return {
        'url': f'jdbc:postgresql://{u.hostname}:{u.port or 5432}{u.path}',
        'user': unquote(u.username or ''),
        'password': unquote(u.password or ''),
        'driver': 'org.postgresql.Driver',
        'fetchsize': '10000',
        # 병렬 조회는 컨테이너 /dev/shm(64MB)을 넘겨 실패한 적이 있다 (12/17 stream-api).
        'sessionInitStatement': 'SET max_parallel_workers_per_gather = 0',
    }


def source_query(stat_date, days=max(WINDOWS)):
    """PostgreSQL에서 미리 거르고 붙인 입력 행. 날짜는 isoformat 문자열이라 SQL에 바로 넣어도 안전하다."""
    since = stat_date - timedelta(days=days - 1)
    low, high = DELAY_RANGE
    return (
        f"SELECT d.date_kst, d.line, d.station_name, {DIRECTION} AS direction, d.dow, "
        f"CAST(to_char(d.scheduled_at AT TIME ZONE 'Asia/Seoul', 'HH24') AS integer) AS hour, "
        f"CAST(to_char(d.scheduled_at AT TIME ZONE 'Asia/Seoul', 'MI') AS integer) AS minute, d.delay_seconds "
        f"FROM delays d "
        f"LEFT JOIN timetable t ON t.event_id = d.timetable_event_id "
        f"LEFT JOIN static_timetable s ON s.event_id = d.timetable_event_id "
        f"LEFT JOIN arrivals a ON a.event_id = d.arrival_id "
        f"WHERE d.date_kst BETWEEN DATE '{since.isoformat()}' AND DATE '{stat_date.isoformat()}' "
        f"AND d.match_status = 'matched_observation_interval' AND d.scheduled_at IS NOT NULL "
        f"AND d.station_name IS NOT NULL AND d.delay_seconds BETWEEN {low} AND {high} "
        f"AND {DIRECTION} IS NOT NULL"
    )


def compute(frame, stat_date, minute=False):
    """입력 DataFrame → delay_stats 행 DataFrame."""
    from pyspark.sql import functions as F

    frame = frame.where(F.col('dow').isin(*WEEKDAYS))
    keys = ['line', 'station_name', 'direction', 'dow', 'hour'] + (['minute'] if minute else [])
    result = None
    for days in WINDOWS:
        part = frame.where(F.col('date_kst') >= F.lit(stat_date - timedelta(days=days - 1)))
        part = part.unionByName(part.withColumn('dow', F.lit('WEEKDAY')))
        stats = (part.groupBy(*keys)
                 .agg(F.avg('delay_seconds').alias('mean_seconds'),
                      F.expr('percentile(delay_seconds, array(0.5, 0.9, 0.95))').alias('p'),
                      F.count(F.lit(1)).alias('samples'))
                 .where(F.col('samples') >= MIN_SAMPLES)
                 .select(F.lit(days).alias('window_days'), *keys,
                         'mean_seconds', F.col('p')[0].alias('p50_seconds'), F.col('p')[1].alias('p90_seconds'),
                         F.col('p')[2].alias('p95_seconds'), 'samples'))
        result = stats if result is None else result.unionByName(stats)
    return result


def write(database_url, stat_date, rows, minute=False):
    """같은 기준일 행을 지우고 넣는다. 한 트랜잭션이라 중간에 실패하면 이전 결과가 그대로 남는다."""
    import psycopg2
    from psycopg2.extras import execute_values

    table = 'delay_stats_minute' if minute else 'delay_stats'
    columns = ['hour', 'minute'] if minute else ['hour']
    values = [(stat_date, r['window_days'], r['line'], r['station_name'], str(r['direction']), r['dow'],
               *(r[column] for column in columns), r['mean_seconds'], r['p50_seconds'], r['p90_seconds'], r['p95_seconds'], r['samples'])
              for r in rows]
    conn = psycopg2.connect(database_url)
    try:
        with conn, conn.cursor() as cur:
            cur.execute(f'DELETE FROM {table} WHERE stat_date = %s', (stat_date,))
            if values:
                execute_values(cur, f'INSERT INTO {table} (stat_date, window_days, line, station_name, direction, dow, '
                                    + ', '.join(columns) + ', mean_seconds, p50_seconds, p90_seconds, p95_seconds, samples) VALUES %s',
                               values, page_size=1000)
    finally:
        conn.close()
    return len(values)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--date', required=True, help='집계 기준일 YYYY-MM-DD (이 날까지의 데이터)')
    parser.add_argument('--resolution', choices=('hour', 'minute', 'both'), default='both')
    args = parser.parse_args()
    stat_date = date.fromisoformat(args.date)
    database_url = os.environ['DATABASE_URL']

    from pyspark.sql import SparkSession
    spark = (SparkSession.builder.appName(f'yeoyu-delay-stats-{stat_date}')
             .config('spark.sql.session.timeZone', 'Asia/Seoul')
             .config('spark.sql.shuffle.partitions', '8')
             .getOrCreate())
    try:
        frame = spark.read.format('jdbc').options(**jdbc_options(database_url),
                                                  query=source_query(stat_date)).load()
        frame = frame.cache()
        for minute in (False, True):
            if args.resolution != 'both' and args.resolution != ('minute' if minute else 'hour'):
                continue
            rows = compute(frame, stat_date, minute=minute).collect()
            written = write(database_url, stat_date, rows, minute=minute)
            print(f'delay_stats resolution={"minute" if minute else "hour"} stat_date={stat_date} rows={written}', flush=True)
        frame.unpersist()
    finally:
        spark.stop()


if __name__ == '__main__':
    main()
