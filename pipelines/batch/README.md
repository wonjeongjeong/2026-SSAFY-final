# 일 배치 (Airflow + Spark)

평일 21:00(저녁 수집이 20:30에 끝난 뒤) Airflow가 하루치 지연을 Spark로 집계해 PostgreSQL `delay_stats`에 넣는다.

2026-12-21부터 같은 작업이 `delay_stats_minute`도 갱신한다. 경로 계산에는 예정 시각 HH:MM별 통계를 사용하고, 기존 시간 단위 표는 보존한다. 기본 실행은 두 통계를 모두 갱신하며 `--resolution minute`으로 분 단위만 재집계할 수 있다. [집계·스냅샷·배포 기준](../../docs/minute-delay-stats.md)을 참고한다.

| 파일 | 역할 |
|---|---|
| [dags/yeoyu_daily.py](dags/yeoyu_daily.py) | DAG: `wait_for_delays` → `delay_stats` → `archive` → `upload_s3` |
| [jobs/delay_stats.py](jobs/delay_stats.py) | Spark 작업: 최근 7일·30일 지연 → 노선·역·방향·요일·시간대별 평균·P50·P90·P95 |
| [../../infra/airflow.compose.yml](../../infra/airflow.compose.yml) | Airflow 웹서버·스케줄러 (LocalExecutor) |
| [../../infra/airflow/Dockerfile](../../infra/airflow/Dockerfile) | Airflow 2.10.5 + Java 17 + pyspark 3.5.3 + PostgreSQL JDBC |

## 작업 흐름
1. **wait_for_delays**: 그날 도착(`arrivals`) 중 지연 행이 아직 없는 것이 0건이 될 때까지 5분마다 확인 (최대 3시간)
2. **delay_stats**: `spark-submit --master local[2] --driver-memory 1g`
   - 입력: 기준일까지 30일, `match_status='matched_observation_interval'`, 지연 −120~1200초
   - 스트림 API([stream_state.py](../../src/subway_collect/stream_state.py))는 이 표의 최신 30일 값을 읽어 추천에 준다 (12/19부터, 전엔 5분마다 직접 집계)
   - 요일: MON..FRI 각각 + `WEEKDAY`(평일 전체). 표본 2건 이상만, 표본 수(`samples`)를 함께 저장
   - 같은 기준일 행을 지우고 다시 넣는다(한 트랜잭션). 여러 번 돌려도 같다
3. **archive**: [archive_day.py](jobs/archive_day.py) — 그날의 행 → Parquet
   - 대상: `positions`·`arrival_samples`·`arrivals`·`delays`(date_kst), `timetable`·`kric_timetable`(fetched_date), `delay_stats`(stat_date), `static_timetable`(날짜 없음 → 표 전체 한 파일)
   - 위치: `data/archive/<표>/date=YYYY-MM-DD/<표>.parquet` (운행일 기준, 11/12~12/08 기존 보관본과 같은 구조·형식), `data/archive/static_timetable/static_timetable.parquet`
   - 임시 파일에 다 쓴 뒤 이름을 바꿔 그 날짜를 통째로 덮어쓴다 → 다시 돌려도 중복 없음. 쓴 뒤 행 수를 DB와 대조
   - DB에 그날 행이 없으면 건드리지 않는다 (DB에서 지운 옛 날짜 보관본 보호). delay_stats가 실패해도 돈다
   - HDFS는 쓰지 않는다 (서버 한 대라 분산·복제 이득이 없고 메모리만 든다, 12/19 결정). 서버 밖 사본은 아래 S3
   - 지난 날짜 한 번에: `sudo docker exec yeoyu-batch-airflow-scheduler-1 python /opt/yeoyu/pipelines/batch/jobs/archive_day.py --date 2026-12-09 2026-12-10 ...`
4. **upload_s3**: [upload_s3.py](jobs/upload_s3.py) — 그날 보관한 파일 + `static_timetable`을 `s3://yeoyu-archive-2026/archive/<같은 경로>`에 올린다
   - 인증: EC2 IAM 역할(인라인 정책 `yeoyu-s3`). 접근 키를 쓰지 않는다. 버킷은 비공개, 서울 리전
   - 파일 지문(sha256)을 S3 메타데이터에 적고, 같은 지문이면 건너뛴다 → 다시 돌려도 중복 없음. 로컬 파일은 지우지 않는다
   - 처음 한 번 전체: `sudo docker exec yeoyu-batch-airflow-scheduler-1 python /opt/yeoyu/pipelines/batch/jobs/upload_s3.py --all`
   - 비용(서울): 저장 $0.025/GB·월 → 하루 약 105MB씩, 12/24까지 약 3GB면 월 약 $0.08. 같은 리전 EC2→S3 전송은 무료

기준일(stat_date) = DAG가 실행되는 날(KST). 금 21:00 실행 → 금요일 기준, 월 21:00 실행 → 월요일 기준.

## 검증 (12/18, 로컬 이미지)
- Spark 결과 360행을 PostgreSQL `percentile_cont`로 직접 계산한 값과 비교: 행 수·표본 수 일치, 평균·P50·P90·P95 차이 10⁻¹³ 이하
- 처리 안 된 도착이 남은 날은 `wait_for_delays`가 기다림(UP_FOR_RESCHEDULE), 다 처리되면 Spark 실행
- 스케줄러를 통한 실행 성공. 메모리: 웹서버 약 650MB, 스케줄러 평소 약 280MB, Spark 실행 중 최대 약 1.05GB

## 서버에서 처음 띄우기 (수집 시간 밖에)
```bash
cd ~/2026-SSAFY-final && git pull
# 1) Airflow 기록용 데이터베이스 (서비스 데이터와 분리)
sudo docker exec subway-postgres createdb -U subway airflow
# 2) .env에 두 줄 추가 (값은 아무도 모르게)
echo "AIRFLOW_SECRET_KEY=$(openssl rand -hex 32)" >> .env
echo "AIRFLOW_ADMIN_PASSWORD=$(openssl rand -base64 18)" >> .env
# 3) 빌드·실행 (이미지 약 2GB, 처음 빌드 몇 분)
sudo docker compose -f infra/airflow.compose.yml up -d --build
# 4) DAG 켜기 (처음엔 꺼진 채로 만들어진다)
sudo docker compose -f infra/airflow.compose.yml exec airflow-scheduler airflow dags unpause yeoyu_daily
```
DAG를 켜면 가장 최근 평일 구간이 바로 한 번 실행된다(Spark 약 1GB). 수집 시간에는 켜지 않는다.

## 자주 쓰는 명령
```bash
AF="sudo docker compose -f infra/airflow.compose.yml exec airflow-scheduler airflow"
$AF dags trigger yeoyu_daily -c '{"stat_date": "2026-12-17"}'      # 특정 기준일 한 번
$AF dags backfill yeoyu_daily -s 2026-11-11 -e 2026-12-16           # 기준일 11/12 ~ 12/17 채우기
$AF dags list-runs -d yeoyu_daily                                   # 실행 기록
ssh -L 8080:127.0.0.1:8080 subway-collector                         # Mac에서 http://localhost:8080 (admin / .env의 AIRFLOW_ADMIN_PASSWORD)
```
메모리가 빠듯하면 웹 화면만 멈춰도 배치는 돈다: `sudo docker compose -f infra/airflow.compose.yml stop airflow-webserver`

## 다음에 붙일 작업
`day_profiles`(pgvector 비슷한 날), 일 리포트 PDF, Elasticsearch 색인, 보관이 자리 잡으면 DB의 오래된 위치 기록 정리
