# 서울 지하철 출발 시각 추천 서비스 (SSAFY 관통, 발표 2026-12-24)

## 작업 방식 (가장 중요)
- 사용자와는 **한국어로, 짧게, 한 번에 한 단계씩** 대화한다. 어려운 용어는 쉬운 말로 풀어 쓴다.
- **코드를 고치기 전에 반드시 먼저 확인받는다.**
  1. 무엇이 문제인지, 어떤 파일의 어디를 어떻게 바꿀지 쉬운 말로 설명한다.
  2. 사용자가 "좋아", "진행해"처럼 승인한 뒤에만 파일을 수정한다.
  3. 수정 후에는 바뀐 내용을 요약하고, 테스트 결과를 보여준다.
- `git commit`, `git push`도 사용자에게 묻고 승인받은 뒤에만 한다.
- 서버에서 무언가를 바꾸는 명령(재시작, 재계산, 데이터 수정·삭제)은 직접 실행하지 말고, 명령어와 설명을 사용자에게 준다.
- 읽기만 하는 조회(SELECT, 로그 보기)는 먼저 실행해도 된다.

## 환경
- 코드: Mac `~/SSAFY/2026-SSAFY-final` → GitHub `wonjeongjeong/2026-SSAFY-final` (main)
  - 12/21부터 Windows PC(`C:\Users\SSAFY\Desktop\2026-SSAFY-final`)에서도 작업. 커밋은 저장소 전용 작성자 설정, push는 사용자가 직접
- 서버: `ssh subway-collector` (EC2 m7i-flex.large, 3.37.51.10), 경로 `~/2026-SSAFY-final`
- DB: PostgreSQL 16 도커 `subway-postgres` (127.0.0.1:5432), 접속 정보는 서버 `.env`의 DATABASE_URL
  - 조회: `sudo docker exec -i subway-postgres psql -U subway -d subway -c "..."`
- 서버 python: 수집기 `/usr/bin/python3`, Kafka·스크립트 `.venv-kafka/bin/python`
- 수집 시간: 평일 06:30–09:30, 17:30–20:30
  - 이 시간엔 금지: `subway-collector`·Flink·Kafka·릴레이 재시작, 지연 재계산, 보관·배치 수동 실행 (데이터가 빠지거나 밀림)
  - 허용 (12/22 변경): `subway-web`·`subway-stream-api` 재시작 (데이터 손실 없음, 화면·추천만 몇 초 끊김. 사용자가 몰리는 08시대는 되도록 피함)
- 공개 주소: `https://yeoyu-subway.duckdns.org` (12/22부터, DuckDNS → 탄력적 IP. nginx → Django(gunicorn) + Vue 127.0.0.1:5173). Netlify·임시 터널은 쓰지 않는다
  - 옛 주소 `3-37-51-10.sslip.io`는 12/22에 끊음(nginx·Django 허용 주소·인증서에서 뺌)
- 보관: 서버 `data/archive/`(Parquet) + S3 `yeoyu-archive-2026`(서울, 비공개, EC2 IAM 역할 `subway-collector-ssm`의 인라인 정책 `yeoyu-s3`, 접근 키 없음)
- Mac 도구: Vue 빌드용 node·npm은 `.venv-web/bin` (git 제외), 테스트 python은 pyarrow·psycopg2가 있는 환경

## 규칙
- 코드 수정·커밋·push는 Mac에서만. 서버는 `git pull` 후 서비스 재시작만. 서버에서 `git add`/`commit`/`apply` 금지.
- `.env`, `.env.save`, 키, pem은 절대 커밋하지 않는다. `git add -A` 전에 `git status`로 확인한다.
- 테스트: 로컬 PostgreSQL 필요. `DATABASE_URL=... SUBWAY_TEST_SCHEMA_PER_ROOT=1 python3 -m unittest discover -s tests`
- 서비스 재시작: `sudo systemctl restart subway-collector subway-stream-api subway-web`
  - `subway-stream-consumer`(옛 Python 소비자)는 12/19부터 꺼 둠(disabled). 실시간 처리는 Flink 컨테이너
- 도커 묶음 (서버에서 `sudo docker compose -f <파일> ...`):
  - `infra/kafka.compose.yml`: Kafka, Redis
  - `infra/flink.compose.yml`: Flink 실시간 처리 (웹 화면 127.0.0.1:8081)
  - `infra/airflow.compose.yml`: Airflow + Spark 일 배치 (웹 화면 127.0.0.1:8080)
- nginx: 설정 원본 `infra/nginx/yeoyu.conf`, 서버 실제 파일 `/etc/nginx/sites-available/yeoyu`(복사본, certbot이 443·리디렉트 추가)
  - 인증서 Let's Encrypt (12/22부터 yeoyu-subway.duckdns.org 하나, 2027-03-22까지), certbot.timer로 자동 갱신. 보안 그룹 80·443 열림 (12/19)
- 웹 코드 반영 (12/19부터 Django + Vue): 서버 `git pull` →
  Vue(`services/frontend`)가 바뀌었으면 `npm ci --prefix services/frontend && npm run build --prefix services/frontend` →
  `sudo systemctl restart subway-web` (재시작 때 collectstatic·웹 시간표 갱신이 자동으로 돈다)
  - `infra/subway-web.service`가 바뀌면 먼저 `sudo install -m 0644 infra/subway-web.service /etc/systemd/system/subway-web.service && sudo systemctl daemon-reload`
    (이걸 빠뜨리면 옛 설정으로 뜬다. 12/19에 한 번 겪음). Django 비밀 설정은 서버 `config/django.env`(git 제외)
  - 웹 테스트: `cd services/web && python -m unittest discover -p "test_*.py"` (12/22 기준 원래 실패 1개 `test_remote_snapshot`, 아래 '지금 풀 문제')
- Flink 되돌리기: `sudo docker compose -f infra/flink.compose.yml down && sudo systemctl enable --now subway-stream-consumer`
- 지연 재계산: `/usr/bin/python3 collector.py --rematch-delays all` (몇 분). 날짜를 여러 개 줄 수도 있다
- GTX-A 시간표 적재: Mac에서 `scp data/GTX-A_시간표.xlsx subway-collector:~/2026-SSAFY-final/data/` → 서버 `/usr/bin/python3 collector.py --load-gtx-timetable data/GTX-A_시간표.xlsx` (같은 파일은 다시 넣어도 그대로, 새 시간표는 `--valid-from 새날짜`)
- 서버 `git pull`이 `__pycache__` 때문에 거부되면: `git checkout -- src/__pycache__ src/subway_collect/__pycache__` 후 다시 (1a29692에서 git 추적 제외, 한 번만)
- 노선별 점검: `/usr/bin/python3 scripts/check_lines.py`
- 보관·S3 (Airflow 컨테이너 안에서, 수집 시간 밖에):
  - 지난 날짜 보관: `sudo docker exec yeoyu-batch-airflow-scheduler-1 python /opt/yeoyu/pipelines/batch/jobs/archive_day.py --date 날짜...` (DB에 없는 날은 0으로 건너뛰고 기존 파일 유지)
  - S3 올리기: `... python /opt/yeoyu/pipelines/batch/jobs/upload_s3.py --date 날짜` 또는 `--all` (같은 파일은 sha256으로 건너뜀)
  - `docker compose ... up -d`는 Airflow 컨테이너를 다시 만들어 돌던 보관 작업을 끊는다. 작업이 끝난 뒤에 한다
  - 화면에서 돌던 `docker exec` 작업은 Ctrl+C만으로 안 멈출 수 있다 → `sudo docker exec yeoyu-batch-airflow-scheduler-1 pkill -f archive_day.py`

## 비용 (AWS 무료 플랜 크레딧, 12/15 기준 남은 금액 US$118.37)
- 지금 쓰는 것: EC2 m7i-flex.large (약 $0.12/시간), EBS gp3 100GB, 탄력적 IP, S3 약 3.3GB(12/19)
  → 합쳐서 하루 약 $3.3. 발표일(12/24)까지 약 $30 예상. S3는 $0.025/GB·월이라 월 약 $0.1 (같은 리전 EC2→S3 전송 무료)
- 하지 말 것 (반드시 사용자에게 먼저 묻기):
  - 인스턴스 유형 올리기, 새 인스턴스·볼륨·스냅샷 만들기, 디스크 늘리기
  - NAT 게이트웨이, 로드밸런서, RDS, 관리형 Kafka(MSK)·Elasticsearch(OpenSearch) 같은 유료 서비스 쓰기
    (Kafka·Flink·Elasticsearch·Airflow·Spark는 이 서버 안 도커로만 돌린다)
  - AWS 리소스를 만들거나 바꾸는 명령 실행 (aws cli 포함)
- 디스크: 100GB 중 사용량이 85%를 넘으면 경고하고 정리를 제안한다 (확인: `df -h /`, 12/19 43%)
  - Parquet은 S3에 같은 사본이 있다. DB 위치 기록은 지우면 그날 지연 재계산(origin_pairing)이 안 된다
- 메모리: 도커 컨테이너를 추가할 때(Airflow, Spark, Elasticsearch 등)는 8GB 안에 들어가는지 먼저 계산해서 알린다 (확인: `free -h`)
- 발표 후(12/24 이후): t3.micro로 내리거나 인스턴스 삭제. 인스턴스를 지우면 탄력적 IP도 해제해야 요금이 안 나간다.
  - 비교(12/19 조사): t3.micro + 디스크 유지 + S3 월 약 $22 / 인스턴스·디스크 삭제 + S3만 월 약 $0.1
- 남은 크레딧은 Claude가 볼 수 없다. 사용자가 AWS 콘솔 → 결제 및 비용 관리 → 크레딧에서 확인한다.

## 데이터 구조
- positions(15초 위치) → arrivals(도착 이벤트) → delays(도착 − 시간표). delays는 도착 1건마다 1행(짝 못 지은 것도 이유와 함께) → 두 수가 같으면 그날 처리 완료
- 보관 (12/19 확인): DB의 positions·arrival_samples는 **12/09부터 계속 쌓이고 자동 삭제가 없다**(하루 약 0.9GB). 11/12~12/08은 Parquet에만 있다
  - 평일 21:00 `archive`가 그날 8개 표를 `data/archive/<표>/date=YYYY-MM-DD/<표>.parquet`로 쓰고, `upload_s3`가 S3 `archive/<같은 경로>`로 올린다
  - 표: positions·arrival_samples·arrivals·delays(date_kst), timetable·kric_timetable(fetched_date), delay_stats(stat_date), static_timetable(표 전체 한 파일)
  - 12/19 대조: DB 138묶음 = 파일 행 수, 서버 176파일 = S3 176파일(3.25GB, 이름·크기 같음)
  - 옛 보관본 11/24~26 arrival_samples가 하루 170만~310만 행(평소 56만)으로 중복 의심. 지연 통계는 delays를 써서 영향 없음
- 도착 규칙: 위치 API의 recptnDt = 이벤트 시각.
  - 이미 보던 열차의 '도착'은 그 시각 그대로 사용 (event_observation)
  - 같은 날 4시간 안에 처음 본 열차가 이미 '도착'이면 제외 (first_seen)
  - 시간표상 출발역 도착 제외 (origin_station), 종착역 도착은 사용
- 시간표
  - 1–8호선: 매일 API로 받음 (timetable)
  - 나머지 표준데이터 xlsx 노선 (static_timetable, direction='*'):
    - 대부분: "같은 숫자 열차번호 + 같은 역 + 같은 종착역"으로 매칭 (terminal_match)
    - 신분당선·9호선·공항철도·GTX-A: 실시간 번호 ≠ 시간표 번호라서 출발역 기준 짝짓기 (origin_pairing)
      - 운행 = 같은 번호·같은 종착역으로 이어진 위치 기록 (종착역이 바뀌거나 4시간 넘게 끊길 때만 나눔 → 공항철도 직통 무정차도 한 운행)
      - 출발역에서 시작한 게 보여야 함. 출발 후 첫 도착역 시각으로 출발역·종착역·급행이 같은 시간표 운행 중 가장 가까운 것과 짝지음
      - 제외: 2등과 60초 안(ambiguous), 출발역 못 봄, 수집 시간대 시작 120초 안에 이미 달리던 열차, 공항철도 검암 출발
      - 한계: 출발역에서 배차 간격의 절반보다 늦게 떠나면 지연이 작게 잡힘
      - 위치 기록이 DB에 있는 날(지금 12/09~)만 짝지을 수 있다. 그 전 날짜는 Parquet 보관이라 origin_not_observed
  - GTX-A (`gtx_timetable.py`, 출처 gtx-a.com/trainT.do): 역별 출발 시각만 있음 → 적재 때 한 번만 "출발역 k번째 출발 = 다음 역 k번째 출발"로 편을 묶어 static_timetable에 저장
    - 편 번호 `GTXA-U1-005` = 구간(U 운정중앙–서울역, S 수서–동탄) + 방향(1 하행, 0 상행) + 순번. 402편, 평일, 시행 2026-11-01
    - 종착역(서울역·운정중앙·수서·동탄 방향 끝)은 시각이 없어 제외. 출발 시각 기준이라 연신내처럼 정차 시간만큼 지연이 작게(−30초) 잡힘
  - 노선별로 기준일(valid_from)이 가장 최신인 시간표만 쓴다
- 주요 코드: `src/subway_collect/derive.py`, `standard_timetable.py`, `stream_state.py`, `db.py`
  - Flink 작업 `pipelines/streaming/flink/yeoyu_stream.py`: derive.py·stream_state.py를 가져다 쓰기만 한다 (규칙을 고치면 Flink에도 그대로 적용)
  - 일 배치 `pipelines/batch/` (DAG `yeoyu_daily`: wait_for_delays → delay_stats(Spark) → archive → upload_s3)
  - stream-api(`stream_state.py`)의 과거 지연은 `delay_stats` 최신 30일 값을 읽는다 (12/19, 전엔 5분마다 직접 집계 → DiskFull)
- 웹 (12/19 팀원이 Django + Vue로 옮김, 124ff03):
  - `services/backend/`: Django API (`/api/network`, `/api/recommendations`, `/api/collector`, `/api/trip/update`). DRF는 안 씀(JsonResponse)
  - `services/frontend/`: Vue 3 화면. 빌드 결과는 `services/backend/static-src/`(git 제외). CSS·favicon은 `services/web/public/`을 가져다 씀
  - `services/web/`: 추천 계산 모듈(planner·raptor·journey_search·prediction·transfers·timetable_data), 노선도 `metro_map.json`(서울시 공식 노선도 배치)
    - 경로 탐색 (12/21): `raptor.py`의 RAPTOR (논문 Delling 외 2012을 보고 직접 구현, 외부 라이브러리 없음). 옛 방식 `journey_search.py`는 되돌리기용으로 남김
      - 빠른 도착 = 앞으로 RAPTOR, 늦은 출발 = 거꾸로 RAPTOR. 대안 = 최선 경로의 환승역을 하나씩 막고 다시 계산(최대 8번, 3개)·노선 제외, 최선보다 허용 범위 넘게 느리거나 되돌아가는 경로는 버림
      - 같은 열차를 탈 수 있는 역이 여러 개면 가장 늦게 탈 수 있는 역에서 탄다(거꾸로는 가장 먼저 내릴 수 있는 역). 대안 3개에 '환승 적게'용 최소 환승 경로를 항상 남김 (12/22)
      - 같은 호선 갈아타기(완행→급행 등)는 공식 환승 시간표에 없어 3분으로 가정, 최대 환승 4번
      - 같은 열차가 번호만 바꿔 이어 달리는 곳(6호선 응암, 2호선 성수 양방향)은 `timetable_data.through_points`가 시간표에서 자동으로 찾는다
        (도착 후 90초 안 같은 역 출발·되돌아가지 않음·도착의 절반 이상·하루 10편 이상) → 환승 0분, 환승 횟수에서 뺌, 화면엔 '그대로 타고 갑니다' (12/22)
      - 되돌리기: 서버 `config/django.env`에 `SEARCH_ENGINE=legacy` → `sudo systemctl restart subway-web`
      - 응답의 `fewer_transfers`는 목록이 아니라 경로 하나(객체)
    - gunicorn: sync 일꾼 2개, timeout 60초. 느린 요청 2개가 일꾼을 다 잡으면 뒤 요청(health 포함)이 줄 서서 기다린다
    - 추천: 목표 도착 시각은 지금~7일(`LIMIT_DAYS`), 목표 4시간 전부터 역산(`WINDOW`). 화면 입력칸도 같은 범위
    - 웹 시간표는 **평일만** 내보낸다(`sync_web_timetable.py`). 주말·공휴일 추천은 안 됨 → 평일 출퇴근 서비스라 그대로 두기로 함(12/19)
- 웹은 팀원과 같이 고친다. 고치기 전에 `git fetch`로 팀원 커밋을 먼저 받는다. 실시간 열차 데이터 형식(Redis `subway:live:v1:*`, `/snapshot`)은 유지한다

## 서버 구성 (결정됨)
- 인스턴스는 올리지 않고 한 대에서 시간대별로 운영 (README 4.4)
- Flink가 지금의 Python 처리를 대신하고, Spark는 21:00 배치 때만 띄운다. 컨테이너마다 mem_limit
- 흐름 (12/19 현재): 수집기 → PostgreSQL → 릴레이(subway-kafka-publisher) → Kafka → Flink → PostgreSQL(arrivals·delays) + Redis → stream-api → Django+Vue(5173) → nginx(HTTPS) → 사용자
  - 일 배치: PostgreSQL → Spark(delay_stats) → Parquet(data/archive) → S3. HDFS는 쓰지 않는다(서버 한 대라 분산·복제 이득 없이 메모리만 듦, 12/19 결정)
  - 교체 ① 완료(12/19): Flink가 Redis 실시간 열차 + arrivals·delays를 쓴다. 수집기·지연 처리 프로세스도 아직 같은 값을 쓴다(같은 ID라 중복 없음)
  - 교체 ②(남음): 수집기의 도착 판정·지연 처리 프로세스 끄기 → Flink만. 그다음 수집기 → Kafka 직접 전송
    - 주의: origin_pairing(9호선 등)은 DB의 위치 기록을 거슬러 읽는다. 직접 전송으로 바꾸면 이 기록을 Flink 상태에 둬야 한다
- 메모리 실측 (서버): 평소 사용 약 2.9GB(Flink 포함, 데이터 들어오기 전), 쓸 수 있는 메모리 약 4.7GB
  - Flink: 시작 직후 JM 210MB + TM 512MB. 실데이터 처리 땐 약 1.2–1.4GB 예상 (12/17 재생 때 Python 처리 최대 833MB)
  - Airflow: 스케줄러 약 270MB (21:00 Spark 때 최대 약 1.5GB), 웹서버 약 460–650MB (꺼 둬도 배치는 돈다)
  - 스왑 1.5–1.6GB 사용 중: 대부분 쉬는 프로세스(옛 Python 소비자 483MB, Airflow 웹서버). 주고받는 양은 거의 0
  - 웹(12/19 Django): gunicorn 일꾼 2개 × 약 450MB ≈ 0.9GB (옛 server.py 420MB). 이때 쓸 수 있는 메모리 4.9GB. 빠듯하면 `--workers 1`

## 해결함 (12/17)
- 역 별칭: 우이신설선 '4.19 민주묘지', 경강선 '세종왕릉' (b96993a)
- 9호선·신분당선·공항철도 번호 불일치 → origin_pairing (fb248a1, 2af854a)
  - 12/15~17 검증, 5분 넘게 어긋난 비율: 9호선 69%→6%, 공항철도 26%→5%, 신분당선 24%→0.1%. 다른 노선은 바뀐 행 0건
  - 매칭률: 9호선 75→55%, 공항철도 90→70%, 신분당선 17→74%
- 1·2·4호선 지연 쏠림 (check_lines ⚠️) → 짝짓기 오류가 아니라 실제 지연으로 판단 (12/15~17 조회, 코드 수정 없음)
  - 시간대가 지날수록 서서히 커짐: 2호선 06:30 −0.3분 → 09:00 +3~6분, 저녁 17:30 +5분 → 19:30 +12분 (12/17은 +4분)
  - 노선을 따라 쌓임: 4호선 하행 끝(안산·초지) +8분, 상행 같은 역(출발 직후) 0~0.5분
  - 덜 붐비는 곳은 정시: 2호선 지선 0분, 5호선 5분 초과 4%
  - 공식 지연 기록과 직접 대조하지는 않았다. check_lines의 쏠림 경고(중앙값 3분 초과)는 이 노선들에선 정상
- 디스크 86% → 32%: 옛 SQLite 29GB 삭제 (PostgreSQL·Parquet와 날짜별 행 수 대조 후), CSV 내보내기 23GB 삭제
  - 자동 CSV 내보내기는 기본 꺼짐 (`export_enabled`, a42499b). 필요하면 `collector.py --export 날짜`

## 해결함 (12/18–19)
- Airflow + Spark 일 배치 (a362f94, c84635d): 평일 21:00 `delay_stats` = 노선·역·방향·요일·시간대별 7·30일 P50/P90/P95
  - Spark 결과 = PostgreSQL percentile_cont (차이 10⁻¹³ 이하). 12/18 21:00 자동 실행 성공 (2분 13초, 115,511행)
  - 12/17은 GTX-A 포함해 다시 계산(115,937행). 11/11~12/15 backfill 진행 중 (12/19, pipelines/batch/README.md)
  - 주의: 이미 실행 기록이 있는 날짜에 `backfill --reset-dagruns`를 쓰면 스케줄러가 먼저 잡아 충돌 → 그 날짜는 `tasks clear`로
- 지연 처리 메모리 1.85GB(옛 5번)는 전체 재계산 때 값. 평소 279MB로 정상
- Flink 실시간 처리 (7307094, a578f14): 서버 교체 ① 완료 (12/19)
  - 12/17 실데이터 재생(위치 690,738건): 도착·지연 82,567건 모두 같음. 4건은 도착 품질 표시만 다름(아래 '지금 풀 문제' 4번), 지연 영향 없음
  - Mac 시험: Kafka→Flink 결과가 기존 코드와 같음, 재시작해도 오프셋을 이어받음
- GTX-A 시간표 없음(옛 2번) → GTX-A 공식 시간표 적재 + origin_pairing (c8b67aa, 서버 적재·12/09~18 재계산 완료)
  - 짝지은 도착 0 → 하루 약 380건(53%). 중간역은 거의 전부, 지연 중앙값 +6~22초, 5분 넘게 어긋남 1.4~3.1% (12/15~18)
- 저장소 정리 (1a29692): git에 올라간 __pycache__ 제외, 옛 SQLite 스키마·이전 스크립트 삭제
- 공개 주소 (b8744ff): Netlify 크레딧 소진(배포마다 차감, 터널 주소가 바뀔 때마다 재배포)으로 옛 터널을 가리켜 502·530
  → 서버 nginx + sslip.io + Let's Encrypt HTTPS로 고정 주소. 비용 추가 없음 (12/22 DuckDNS 주소로 바꿈)

## 해결함 (12/19 저녁)
- 노선도 (92e4c62): 서울시 공식 노선도 배치대로 다시 그림. 2호선 원, 45° 단위 직선, 환승역 흰 캡슐 + 호선 색 원, GTX-A 흰 점선. 역 566·구간 681
- 옛 Python 소비자(`subway-stream-consumer`): 이미 꺼져 있음 확인. 수집기는 끄면 안 됨
- DiskFull (a7585a2): stream-api가 5분마다 30일 지연을 직접 집계하다 PostgreSQL 병렬 쿼리가 `/dev/shm` 64MB를 넘김(3일간 4번)
  → `delay_stats` 최신 30일 값을 읽음. 서버 반영 후 오류 0건, 쿼리 32ms. 최근 지연은 Flink 실시간 값이 따로 반영
- Parquet 자동 보관 (ca4bd82) + S3 업로드·보관 대상 확대 (a277db5): 서버 반영, 11/12~12/18 보관·S3 업로드 완료(위 '데이터 구조')
  - 보관 읽기가 하루 30분+ 걸리던 문제: 서버 쪽 커서가 표 전체를 기본 키 순서로 훑음 → `SET cursor_tuple_fraction = 1`로 날짜 색인 사용
- Django + Vue 이전 (팀원 124ff03·df60104): 서버 반영 확인(gunicorn, 화면·API 200, 노선도 그대로, 오류 로그 없음)
- 추천 (02f967d): 48시간 제한 → 7일, 목표 4시간 전부터 탐색, 역 이름 비교 캐시
  - 느린 원인은 범위가 아니라 경로마다 역 이름 정규식을 다시 돌린 것(추천 1회 약 700만 번). 결과 같음, Mac 10초 → 3~4.6초 (서버는 15초 → 5~6초 예상)
- 저장소 정리 (f6d712f): 안 쓰는 파일 18개 삭제 — 옛 웹 서버 `server.py`·옛 화면 JS·index.html, netlify.toml, korail-board.json,
  Windows 수집 실행 파일 7개, 옛 문서 4개(4-week-service-plan·operations·live-route-draft·proposal-text). 필요하면 git 기록(02f967d)에서 되살림
  - 도착 시각 입력칸: 지금~7일만 고를 수 있게(min·max + 검색 전 확인)

## 해결함 (12/21)
- 08:20 출근 시간 "경로 추천 결과가 안 나옴" (휴대폰: 스피너 멈추고 그대로, PC: 스피너만 돎)
  - 원인 ① 화면 버그: 검색 중에 입력을 바꾸면 `busy`가 풀리지 않아 이후 검색 버튼이 아무 요청도 안 보냄
    (nginx 기록: 수집기 조회는 계속되는데 추천 POST 0건). 메모리·스왑은 원인 아님(08:20 스왑 입출력 거의 0, OOM 없음)
    → 팀원 `1bb0d5c`(진행 중 요청 취소 + busy 해제, 12:33 서버 반영). 헤드리스 크롬으로 PC·휴대폰 크기 재현 후 해결 확인
  - 원인 ② 느린 탐색: 옛 방식은 추천 1회에 부분 경로 54만~70만 개를 만들어 4~18초. 끊긴 요청이 일꾼을 잡아 health도 34.9초 대기
    → RAPTOR로 교체 (`05f296a`, `10dbf61`, 14:04 서버 반영)
- RAPTOR 검증: 무작위 150쌍 최선 경로 = 옛 방식, 탈 수 없는 경로 0, 대안 겹침 88%. 이어 타기 60/60 같음
  - 서버 추천 중앙값 9.0초 → 1.3초(최대 4.3초), 부하 중 health 2.3초
  - 오늘 아침 실시간 지연 재생(07:16·08:20·08:50, DB delays로 Redis 스냅샷 재구성, 읽기만): 30/30 같음, 실시간 보정 구간 포함, 약 8배 빠름
  - 새절→역삼 대안 1개(6→2)였던 것 → 4개(6|2, 6|4|2, 6|경의중앙|2, 6|3|2)
- '환승 적은 경로' 탭 오류 `(d.fewer_transfers || []) is not iterable` (124ff03부터, 15초 자동 갱신마다 '갱신 실패') → App.vue 수정 (`10dbf61`)
- 서버 반영 확인: `02f967d`·`f6d712f`·`1bb0d5c`·`10dbf61` (웹 HEAD 10dbf61)
- Flink 실데이터 확인 (14:26, 읽기만): 12/19 15:35부터 계속 실행, 재시작·예외 0, 체크포인트 2,811번 실패 0, Kafka 밀림 0,
  오늘 도착 41,813 = 지연 41,813, TM 로그 오류 0, 메모리 TM 1.04GB + JM 153MB
  - 도착·지연은 수집기도 같은 ID로 쓰고 있어 DB만으로는 Flink 결과를 따로 구분할 수 없다 (일치 검증은 12/17 재생)
  - 옛 Python 소비자 그룹 `subway-state-v1`은 꺼 둬서 Kafka 밀림이 계속 쌓임(약 34만) → 정상
- 교체 ②는 **발표 후로 미룸** (12/21 결정): 수집기 도착 판정은 끌 설정이 없고 위치 저장 함수 안에 있음(`derive.py` save_positions),
  지연 계산은 `maintenance.py` 프로세스 → 끄려면 수집기 코드 수정. 발표에서는 "Flink가 실시간 처리, 전환 기간이라 옛 처리가 백업으로 병행"

## 해결함 (12/22)
- 12/21 커밋 31개(팀원 포함, HEAD a89b428) 확인: 팀원이 `delay_stats_minute` 표(분 단위 지연 통계, 보관 대상 추가)와
  stream-api `known_positions`(15초마다 최근 30분 위치·지연 조인, `PROGRESS_RETENTION_SECONDS = 1800`)를 넣음
  - 서버: 서비스 모두 정상, 24시간 실제 오류 0. 12/21 21:00 첫 자동 배치 성공(delay_stats → archive → upload_s3, S3 185파일 3.41GB)
  - 테스트 `test_batch_jobs`의 "30일 직접 집계 금지" 검사가 known_positions의 `FROM delays d`에 걸려 실패 → 30일 범위 문구로 검사 (2a247af)
  - prediction 테스트 4개는 팀원이 고침 → 웹 테스트 실패는 `test_remote_snapshot` 1개만
- 화면 (e5682a6): 탭 이름·순서 = 가장 늦게 출발(도착 기준 기본) · 가장 빨리 도착 · 추천 (N분 여유) · 환승 적게
  - 출발·도착 말풍선 글씨가 짙은 초록 규칙에 덮여 안 보임 → 흰색. 노선도 '전체'·⛶ 버튼이 첫 화면(2호선 맞춤 확대)과 같게
- 녹번↔새절에서 새절→불광(6)→녹번(3)이 안 나옴 (88d597c): 6호선 응암 순환 열차가 두 번째 응암에서 잘려 구산→응암 구간이 사라짐
  → 출발역 재방문이라도 도착 시각이 있으면 같은 운행. 6호선 운행 503→340, 다른 노선 변화 0. 불광→새절 50분+ → 10분
- 경로 최종 점검 (Mac, 12/22 시간표, 835쌍, 07:00·16:30 기준):
  - 실제 시간표로 정확한 최단 도착(연결 스캔)을 따로 계산해 비교 → 784쌍 같음, 나머지 51쌍은 같은 호선 갈아타기 3분 가정(42)·최대 환승 4번(9) 때문. **놓친 빠른 길 0**
  - 끊긴 구간: 6호선 순환 반대 방향(정상)과 경의중앙선 문산–운천–임진강(원본 시간표에 열차 없음)만 남음
  - 같은 역을 두 번 지나는 경로 63→17 (93fafc8): 명일→지평이 5호선으로 공덕까지 갔다가 경의중앙선으로 왕십리를 되돌아옴 등.
    남은 17은 급행이 목적지를 지나쳐 완행으로 돌아오기·한 역 뒤로 가서 급행 타기처럼 실제로 더 빠른 경우
  - 같은 수정에서 '환승 적게' 탭이 대안 3개 잘림 때문에 환승 많은 경로를 보이던 것(덕소→계양) 수정
  - 6,370건(4탭×2시간대) 전후 비교: 빠른 도착의 도착·늦은 출발의 출발 시각 변화 0, 환승 적게 환승 줄어듦 4·늘어남 0
- 새절→녹번이 응암에서 '6호선→6호선 환승'(3분 잡아 다음 열차)으로 나옴: 시간표는 응암 도착 열차와 30초 뒤 응암순환 출발 열차를 따로 둠(165편 모두).
  2호선 순환선도 성수에서 바퀴마다 번호가 바뀜 → 이어 달리는 곳 자동 인식, 환승 0분·횟수 제외. 새절→녹번 07:48 → 07:44, 환승 2 → 1
  - 비교 6,370건: 바뀐 181건 모두 같거나 나아짐(빠른 도착 12건 빨라짐, 보통 4.5분·최대 12분). 환승 적게 1건(남위례→회기)은 최선이 12분 빨라져 환승 1번 경로가 허용 범위 밖으로 빠짐
- 화면: 노선도 위 실시간 열차 사각형 삭제(같은 역에 같은 색 4~5개가 겹쳐 알아보기 어려움, 빨간 테두리 = 급행이었음),
  PC 결과 패널 440 → 480px·탭 한 줄(이름 줄바꿈 없음). 팀원 d6b71ac(환승 'N분 소요', 근거·출처 삭제, 자동 스크롤)과 합침
- 서버 SSH(22번)가 Mac에서 시간 초과(12/22 오전) → 공개 주소·화면 파일로만 반영 확인. 보안 그룹 SSH 허용 IP 확인 필요

## 지금 풀 문제
1. 공항철도: 검암 출발 운행 제외 중, 나머지 약 5% 어긋남
2. 표준데이터 적재 때 번호가 겹치는 운행을 건너뜀 (skipped_number_clash) → 건수 확인 후 재적재 여부 결정
3. 12/22 오후 커밋(이어 달리는 열차·사각형 삭제·탭 한 줄) 서버 반영: `git pull` → Vue 빌드 → `sudo systemctl restart subway-web`.
   반영 뒤 새절→녹번(응암 '그대로 타고 갑니다'), PC 결과 탭 한 줄 확인. 오전 커밋 4개는 반영됨(화면 파일 해시 일치)
   - Mac → 서버 SSH가 안 됨: AWS 콘솔 보안 그룹 22번 허용 IP 확인
   - 수집 시간 실사용 확인 (RAPTOR + 실시간 지연, 추천 시간, 오류 로그). 문제가 있으면 `SEARCH_ENGINE=legacy`로 되돌리기
4. `reclassify_arrivals`가 '나중에 수집된' 위치까지 봐서 first_seen을 event_observation으로 바꿈 (12/17 4건, 지연 영향 없음). Flink는 고침
5. web 테스트 `test_remote_snapshot` 1개 실패 (7c8eb72부터, 팀원에게 전달함)
6. `services/web/live_gateway_remote.py`(Mac 개발용 SSH 조회)에 30일 지연 직접 집계 쿼리가 남음 → `delay_stats` 읽기로 (팀원에게 전달함)
7. (제안만, 승인 전) 추천 관련 남은 개선
   - nginx 로그에 `$request_time`·`$upstream_response_time` 추가, 추천 1회마다 단계별 시간 한 줄 로그
   - 화면: 오래 걸리면 "시간이 걸리고 있어요" 안내·다시 시도, 요청 시간 제한
   - 웹 재시작 직후 첫 추천 4~5초(시간표 읽기) → 재시작 때 미리 읽기
   - 대안 표시: 3→신분당→2(녹번→역삼)처럼 느리지만 허용 범위 안인 경로가 대안으로 뜸 → 그대로 두기로 함(12/21). 필요하면 화면에 "N분 더 걸림" 표시
   - 작은 버그: 출발역에 이미 고른 역과 같은 이름을 다시 입력하면 선택이 지워짐
   - (12/22) '가장 늦게 출발'·'추천': 되돌아가기 수정 뒤 44건(6,370건 중)은 출발 같고 도착이 늦어짐(보통 2분, 최대 8.5분, 모두 목표 안).
     거꾸로 탐색은 도착 시각을 따로 기록하지 않아서. 필요하면 같은 출발 중 도착 빠른 쪽을 고르게
   - 같은 호선 갈아타기 3분 가정이 9호선 급행↔일반(같은 승강장 맞은편)엔 길 수 있음 → 역별 실제 값 확인 후 조정
8. 데이터 확인: 1호선 K1265(용산→부평 23:09) 시간표에 경원선 역 36행이 섞임(원본 data.go.kr 12/18). 경의중앙선 문산–운천–임진강 열차 없음
9. stream-api `known_positions`(팀원 12/21) 15초마다 30분 조인 → 수집 시간 DB 부하·응답 시간 확인 (읽기 조회)
10. 발표 후 결정: DB 위치 기록 자동 삭제(S3 업로드가 끝난 N일 전 날짜만, 지우면 그날 재계산 불가)
11. (급하지 않음) 디스크 남은 정리: 옛 백업 1.8GB, vscode-server 옛 버전 약 2GB. Mac `.venv-web`(461MB)은 Vue 빌드가 끝나면 지워도 됨

## 명세 대비 현황 (12/19 코드 대조)
- 57개 중 완료 13 / 부분 25 / 미착수 19, Must 40개 중 13개 완료 (Flink 반영 전 기준, Django·Vue·보관 반영 후 다시 셀 것)
- 필수 스택: Django ✅(DRF는 아님), Vue 3 ✅, Spark·Airflow ✅, Flink ✅(교체 ①), Parquet + S3 ✅(HDFS 대신, 결정)
  - 남은 것: pgvector, Elasticsearch. Kafka는 릴레이 경유(직접 전송 남음)
- 고정 공개 주소(HTTPS) 해결 (12/19)

## 이후 일정
- 12/18: Airflow + Spark 일일 배치 ✅
- 12/19: Flink 교체 ① ✅, GTX-A 시간표 ✅, 저장소 정리 ✅, 공개 주소(nginx) ✅,
  노선도 ✅, DiskFull ✅, Parquet 보관 + S3 ✅, Django + Vue(팀원) ✅, 추천 7일·속도 ✅, 파일 18개 정리 ✅
- 12/21 (월): 추천 결과 안 나옴 원인 확인·해결(화면 busy 버그 + RAPTOR 교체) ✅
  - 아래는 이날 하지 못했으면 다음으로 넘김
  - 06:30 이후 Flink 실데이터 확인(실시간 열차 화면, 도착·지연 일치, 메모리) → 교체 ②, Kafka 직접 전송
  - 수집 시간에 웹 확인: Django 메모리, 추천 시간, 실시간 열차 표시
  - 21:00 첫 자동 배치 확인: delay_stats → archive → upload_s3 모두 성공, S3에 12/21 파일 생김 ✅ (12/22 확인)
  - 추천에 P90 "안정 출발" + 과거 날짜로 정시 도착률 재현 (추천 코드는 팀원과 조율)
- 12/22 (화): 팀원 커밋 확인, 탭 이름·말풍선·노선도 버튼, 6호선 응암 순환, 경로 최종 점검·되돌아가기 수정 ✅ (서버 반영 ✅)
  - 오후: 이어 달리는 열차(응암·성수), 실시간 열차 사각형 삭제, 결과 탭 한 줄 ✅ → 서버 반영 남음
- 12/20–22: pgvector, (선택) Elasticsearch 역 검색·AI 에이전트
- 12/23: 문서, 발표 자료, 리허설
- 12/24: 발표, 이후 서버 다운그레이드 또는 삭제
