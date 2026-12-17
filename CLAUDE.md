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
- 서버: `ssh subway-collector` (EC2 m7i-flex.large, 3.37.51.10), 경로 `~/2026-SSAFY-final`
- DB: PostgreSQL 16 도커 `subway-postgres` (127.0.0.1:5432), 접속 정보는 서버 `.env`의 DATABASE_URL
  - 조회: `sudo docker exec -i subway-postgres psql -U subway -d subway -c "..."`
- 서버 python: 수집기 `/usr/bin/python3`, Kafka·스크립트 `.venv-kafka/bin/python`
- 수집 시간: 평일 06:30–09:30, 17:30–20:30 (이 시간엔 서버 재시작·재계산 금지)

## 규칙
- 코드 수정·커밋·push는 Mac에서만. 서버는 `git pull` 후 서비스 재시작만. 서버에서 `git add`/`commit`/`apply` 금지.
- `.env`, `.env.save`, 키, pem은 절대 커밋하지 않는다. `git add -A` 전에 `git status`로 확인한다.
- 테스트: 로컬 PostgreSQL 필요. `DATABASE_URL=... SUBWAY_TEST_SCHEMA_PER_ROOT=1 python3 -m unittest discover -s tests`
- 서비스 재시작: `sudo systemctl restart subway-collector subway-stream-consumer subway-stream-api subway-web`
- 지연 재계산: `/usr/bin/python3 collector.py --rematch-delays all` (몇 분)
- 노선별 점검: `/usr/bin/python3 scripts/check_lines.py`

## 비용 (AWS 무료 플랜 크레딧, 12/15 기준 남은 금액 US$118.37)
- 지금 쓰는 것: EC2 m7i-flex.large (약 $0.12/시간), EBS gp3 100GB, 탄력적 IP
  → 합쳐서 하루 약 $3.3. 발표일(12/24)까지 약 $30 예상.
- 하지 말 것 (반드시 사용자에게 먼저 묻기):
  - 인스턴스 유형 올리기, 새 인스턴스·볼륨·스냅샷 만들기, 디스크 늘리기
  - NAT 게이트웨이, 로드밸런서, RDS, 관리형 Kafka(MSK)·Elasticsearch(OpenSearch) 같은 유료 서비스 쓰기
    (Kafka·Elasticsearch·Airflow·Spark는 이 서버 안 도커로만 돌린다)
  - AWS 리소스를 만들거나 바꾸는 명령 실행 (aws cli 포함)
- 디스크: 100GB 중 사용량이 85%를 넘으면 경고하고, 오래된 Parquet·SQLite 원본 정리를 제안한다 (확인: `df -h /`)
- 메모리: 도커 컨테이너를 추가할 때(Airflow, Spark, Elasticsearch 등)는 8GB 안에 들어가는지 먼저 계산해서 알린다 (확인: `free -h`)
- 발표 후(12/24 이후): t3.micro로 내리거나 인스턴스 삭제. 인스턴스를 지우면 탄력적 IP도 해제해야 요금이 안 나간다.
- 남은 크레딧은 Claude가 볼 수 없다. 사용자가 AWS 콘솔 → 결제 및 비용 관리 → 크레딧에서 확인한다.

## 데이터 구조
- positions(15초 위치, 최근 5일만 DB, 이전은 `data/archive/*.parquet`) → arrivals(도착 이벤트) → delays(도착 − 시간표)
- 도착 규칙: 위치 API의 recptnDt = 이벤트 시각.
  - 이미 보던 열차의 '도착'은 그 시각 그대로 사용 (event_observation)
  - 같은 날 4시간 안에 처음 본 열차가 이미 '도착'이면 제외 (first_seen)
  - 시간표상 출발역 도착 제외 (origin_station), 종착역 도착은 사용
- 시간표
  - 1–8호선: 매일 API로 받음 (timetable)
  - 나머지 10개 노선: 표준데이터 xlsx (static_timetable, direction='*').
    "같은 숫자 열차번호 + 같은 역 + 같은 종착역"으로 매칭 (terminal_match)
  - 노선별로 기준일(valid_from)이 가장 최신인 시간표만 쓴다
- 주요 코드: `src/subway_collect/derive.py`, `standard_timetable.py`, `stream_state.py`, `db.py`

## 지금 풀 문제
1. 9호선·신분당선·GTX-A: 실시간 열차번호 ≠ 시간표 번호.
   - 9호선 실시간 9516은 시간표 E9516보다 모든 역에서 약 28분 이르다 (공식 xlsx·KRIC 둘 다 같은 시간표 → 시간표는 최신).
   - 신분당선 실시간 번호는 `1`, `10` 형태, 시간표는 `B190` 형태.
   - GTX-A는 시간표가 없다.
   - 다음 단계: 같은 실시간 번호가 매일 같은 시각에 오는지 확인 → 고정이면 대응표, 아니면 지연 계산에서 제외
2. 공항철도: 약 10%가 역마다 일정하게 5분 넘게 어긋남 (시간표는 최신, 실시간 번호 문제) → 잘못 짝지은 운행을 걸러내는 규칙
3. 역 별칭: 우이신설선 '4.19 민주묘지'→'4.19민주묘지' (550건), 경강선 '세종왕릉'→'세종대왕릉' (96건)
4. 2호선 지연 중앙값 +6.1분 (1·4호선도 ⚠️): arrivals.quality별(event_observation vs bounded_observation) 지연 분포 비교

## 이후 일정
- 12/18: Airflow + Spark 일일 배치 → `delay_stats` (P50/P90/P95)
- 12/21: 추천에 P90 "안정 출발" + 과거 날짜로 정시 도착률 재현
- 12/22: (선택) Elasticsearch 역 검색, AI 에이전트
- 12/23: 문서, 발표 자료, 리허설
- 12/24: 발표, 이후 서버 다운그레이드 또는 삭제
