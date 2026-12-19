"""여유 일 배치 DAG: 평일 21:00 (저녁 수집이 20:30에 끝난 뒤).

1. wait_for_delays: 그날 도착이 모두 지연 계산까지 끝났는지 확인 (끝날 때까지 5분마다 다시 봄)
2. delay_stats: Spark로 최근 7일·30일 지연 통계 → PostgreSQL delay_stats
3. archive: 그날의 위치·도착·지연·시간표·통계 → Parquet (data/archive/<표>/date=YYYY-MM-DD/)
   delay_stats가 실패해도 보관은 돈다 (trigger_rule=all_done). 다시 돌리면 그 날짜 파일을 덮어쓴다.
4. upload_s3: 그날 보관한 파일을 S3(YEOYU_S3_BUCKET)에 올린다. 같은 파일(sha256)은 건너뛴다.

stat_date(집계 기준일)는 DAG가 실행되는 날(KST)이다. Airflow의 논리 날짜(logical date)는 구간의 시작이라
하루 앞(직전 평일)으로 보이므로, 기준일은 구간의 끝(data_interval_end)으로 정한다.
  - 지난 날짜 채우기: airflow dags backfill yeoyu_daily -s 2026-11-11 -e 2026-12-16  → 기준일 11/12 ~ 12/17
  - 특정 날짜 한 번: airflow dags trigger yeoyu_daily -c '{"stat_date": "2026-12-17"}'
다음에 붙일 작업: day_profiles(pgvector), 일 리포트 PDF, Elasticsearch 색인.
"""
import os

import pendulum
from airflow import DAG
from airflow.operators.bash import BashOperator
from airflow.sensors.python import PythonSensor
from airflow.utils.trigger_rule import TriggerRule

ROOT = os.environ.get('YEOYU_ROOT', '/opt/yeoyu')
STAT_DATE = ("{{ dag_run.conf.get('stat_date') if dag_run and dag_run.conf and dag_run.conf.get('stat_date') "
             "else data_interval_end.in_timezone('Asia/Seoul').to_date_string() }}")
SPARK_SUBMIT = (
    "spark-submit --master 'local[2]' --driver-memory 1g "
    "--conf spark.ui.enabled=false --jars /opt/spark-jars/postgresql.jar "
)


def delays_ready(stat_date):
    """그날 도착 중 아직 지연 행이 없는 것이 0건이면 준비 완료."""
    import psycopg2

    conn = psycopg2.connect(os.environ['DATABASE_URL'])
    try:
        with conn.cursor() as cur:
            cur.execute('SET max_parallel_workers_per_gather = 0')
            cur.execute('SELECT count(*) FROM arrivals a LEFT JOIN delays d ON d.arrival_id = a.event_id '
                        'WHERE a.date_kst = %s AND d.arrival_id IS NULL', (stat_date,))
            pending = cur.fetchone()[0]
    finally:
        conn.close()
    print(f'stat_date={stat_date} arrivals_without_delay={pending}')
    return pending == 0


with DAG(
    dag_id='yeoyu_daily',
    description='지연 통계(delay_stats) + Parquet 보관 + S3 업로드 일 배치',
    schedule='0 21 * * 1-5',
    start_date=pendulum.datetime(2026, 11, 11, tz='Asia/Seoul'),   # 첫 구간의 끝 = 11/12 21:00 (수집 첫 평일)
    catchup=False,
    max_active_runs=1,
    default_args={'retries': 2, 'retry_delay': pendulum.duration(minutes=10)},
    tags=['yeoyu'],
) as dag:
    wait_for_delays = PythonSensor(
        task_id='wait_for_delays',
        python_callable=delays_ready,
        op_kwargs={'stat_date': STAT_DATE},
        mode='reschedule',            # 기다리는 동안 자리를 차지하지 않는다
        poke_interval=300,
        timeout=3 * 3600,
    )
    delay_stats = BashOperator(
        task_id='delay_stats',
        bash_command=SPARK_SUBMIT + f'{ROOT}/pipelines/batch/jobs/delay_stats.py --date {STAT_DATE}',
        execution_timeout=pendulum.duration(minutes=30),
    )
    archive = BashOperator(
        task_id='archive',
        bash_command=f'python {ROOT}/pipelines/batch/jobs/archive_day.py --date {STAT_DATE}',
        trigger_rule=TriggerRule.ALL_DONE,
        execution_timeout=pendulum.duration(minutes=30),
    )
    upload_s3 = BashOperator(
        task_id='upload_s3',
        bash_command=f'python {ROOT}/pipelines/batch/jobs/upload_s3.py --date {STAT_DATE}',
        execution_timeout=pendulum.duration(minutes=30),
    )
    wait_for_delays >> delay_stats >> archive >> upload_s3
