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
  - 나머지 표준데이터 xlsx 노선 (static_timetable, direction='*'):
    - 대부분: "같은 숫자 열차번호 + 같은 역 + 같은 종착역"으로 매칭 (terminal_match)
    - 신분당선·9호선·공항철도: 실시간 번호 ≠ 시간표 번호라서 출발역 기준 짝짓기 (origin_pairing)
      - 운행 = 같은 번호·같은 종착역으로 이어진 위치 기록 (종착역이 바뀌거나 4시간 넘게 끊길 때만 나눔 → 공항철도 직통 무정차도 한 운행)
      - 출발역에서 시작한 게 보여야 함. 출발 후 첫 도착역 시각으로 출발역·종착역·급행이 같은 시간표 운행 중 가장 가까운 것과 짝지음
      - 제외: 2등과 60초 안(ambiguous), 출발역 못 봄, 수집 시간대 시작 120초 안에 이미 달리던 열차, 공항철도 검암 출발
      - 한계: 출발역에서 배차 간격의 절반보다 늦게 떠나면 지연이 작게 잡힘
  - 노선별로 기준일(valid_from)이 가장 최신인 시간표만 쓴다
- 주요 코드: `src/subway_collect/derive.py`, `standard_timetable.py`, `stream_state.py`, `db.py`

## 서버 구성 (결정됨)
- 인스턴스는 올리지 않고 한 대에서 시간대별로 운영 (README 4.4)
- Flink가 지금의 Python 처리를 대신하고, Spark는 21:00 배치 때만 띄운다. 컨테이너마다 mem_limit
- 추정 메모리: 상시 약 5.9GB, 배치 때 약 7.1GB (7.6GB + 스왑 2GB)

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

## 지금 풀 문제
1. 공항철도: 검암 출발 운행 제외 중, 나머지 약 5% 어긋남
2. GTX-A: 시간표 없음 → 지연 계산 제외 (화면에 "지연 정보 없음")
3. 표준데이터 적재 때 번호가 겹치는 운행을 건너뜀 (skipped_number_clash) → 건수 확인 후 재적재 여부 결정
4. stream-api 30일 집계에서 shm 오류 (컨테이너 /dev/shm 64MB) → delay_stats 배치로 대체
5. 지연 처리 프로세스 메모리 약 1.85GB → Airflow·Spark 올리기 전에 원인 확인
6. (급하지 않음) 디스크 남은 정리: 옛 백업 1.8GB, vscode-server 옛 버전 약 2GB

## 이후 일정
- 12/18: Airflow + Spark 일일 배치 → `delay_stats` (P50/P90/P95). 먼저 지연 처리 메모리(5번) 확인
- 12/21: 추천에 P90 "안정 출발" + 과거 날짜로 정시 도착률 재현
- 12/22: (선택) Elasticsearch 역 검색, AI 에이전트
- 12/23: 문서, 발표 자료, 리허설
- 12/24: 발표, 이후 서버 다운그레이드 또는 삭제
