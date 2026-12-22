# 여유 (YEOYU): 서울 지하철 출발 시각 추천 서비스 기획서

> 목표 도착 시각을 입력하면, 실제 열차 시간표와 실시간 열차 위치·과거 지연 이력을 엮어 **"몇 시 몇 분, 몇 번 열차를 타면 되는지"**를 알려 주는 웹 서비스

| 항목 | 내용 |
|---|---|
| 팀 | 2인 (A: 수집·스트림·실시간, B: 배치·서비스) |
| 저장소 | final-pjt (`2026-SSAFY-final`) |
| 문서 기준일 | 2026-12-17 |
| 원 기획서 | [docs/final-proposal.pdf](docs/final-proposal.pdf) (2026-11-10) |
| 수집기·운영 안내 | [docs/collector-guide.md](docs/collector-guide.md) (이전 README) |

**표기 규칙.** 이 문서는 확인한 사실과 계획을 구분한다.

- ✅ **확인**: 코드로 구현했고 실제 데이터나 테스트로 동작을 확인함 (확인 날짜·근거 표기)
- 🔄 **전환**: 동작하는 구현이 있지만, 과제 기술 스택에 맞게 다른 기술로 옮겨야 함
- 🔶 **계획**: 아직 구현 전이며, 이 문서가 정한 설계
- ❓ **미확인**: 확인하지 못함. 확인 방법을 같이 적음

## 한눈에 보기: 과제 기술 스택과 이 프로젝트의 역할

최종 프로젝트는 **Kafka · Flink · PostgreSQL(pgvector) · Airflow + Spark · Elasticsearch · Hadoop HDFS · RAG·Agent · Django + Vue**로 데이터 기반 웹 서비스를 만드는 것이 목표다. 여유는 수집·실시간 추천을 먼저 Python 표준 라이브러리로 만들어 검증했고, 이제 각 역할을 과제 스택으로 옮긴다. **계산 규칙(도착 판정, 시간표 매칭, 경로 탐색)은 그대로 두고 실행 기반만 바꾼다.**

| 기술 | 여유에서 맡는 일 | 입력 → 출력 | 지금 구현 | 상태 |
|---|---|---|---|---|
| **Kafka** | 수집기가 보낸 위치·도착정보를 토픽에 쌓아 수집과 처리를 분리 | API 응답 행 → `subway.positions.raw.v1`, `subway.arrivals.raw.v1` | 수집기가 DB에 쓴 뒤 별도 릴레이가 DB를 읽어 Kafka로 전송 | 🔄 수집기가 Kafka로 직접 전송 |
| **Flink** | 들어오는 위치를 열차별로 이어 **도착 판정(분류)** → 시간표와 짝지어 **지연 계산** → 품질 등급 분류 | 위치 토픽 → `arrivals`·`delays`(PostgreSQL), 최신 상태(Redis) | Python 소비자(`stream_pipeline.py`)와 지연 처리 프로세스 2개로 나뉨 | 🔄 PyFlink 작업 1개로 통합 |
| **PostgreSQL** | 서비스 원본: 위치(최근분)·도착·지연·시간표·통계. 같은 데이터는 `event_id`로 갱신 | 처리 결과 → 표 | PostgreSQL 16 ([sql/postgres/schema.sql](sql/postgres/schema.sql)) | ✅ 12/15 전환 |
| **pgvector** | ① **비슷한 날 찾기**: 노선·시간대별 지연 패턴을 벡터로 만들어 오늘 아침과 가장 비슷한 과거 날을 찾고, 그날 지연으로 아직 관측이 없는 구간을 보정 ② RAG 근거 문단 임베딩 검색 | `day_profiles`, `knowledge_chunks` → 유사한 날·근거 문단 | 없음 | 🔶 |
| **Airflow + Spark** | 평일 21:00 하루치 지연 집계(`delay_stats`), 일 리포트(PDF), 비슷한 날 벡터 생성, 장기 보관 적재 | 그날 `delays` → 집계·리포트·Parquet | `delay_stats` 표만 있음, 집계는 스트림 API가 5분마다 직접 계산 | 🔶 |
| **Elasticsearch** | 바뀐 데이터만 색인해 역·지연 리포트를 한국어 형태소(nori)·초성으로 검색, 검색어 강조 | 노선도 역, `delay_stats` → 색인 `stations`, `delay_reports` | 브라우저 안 목록 검색 | 🔶 |
| **Hadoop HDFS** | 날짜별 원본·가공·집계·리포트를 장기 보관하고 기간 추이 분석의 입력으로 제공 | PostgreSQL에서 오래된 날짜 → `/subway/...` Parquet | 로컬 `data/archive/<표>/date=…/*.parquet` (12/15) | 🔄 HDFS로 옮김 |
| **RAG·Agent** | "내일 9시까지 역삼" 같은 문장 → 역·시각 해석 → 추천 API 호출 → 계산 기준·지연 통계를 근거로 설명 | 사용자 문장 → 추천 + 출처 있는 답 | 없음 | 🔶 |
| **Django + Vue** | 추천·실시간 JSON API와 웹 화면(노선도, 추천 결과, 리포트, AI 비서) 제공 | DB·Redis·추천 엔진 → JSON, 화면 | Django API가 계산, Vue 컴포넌트가 화면 상태·이벤트 관리 | 🔄 |
| Redis (추가) | 열차별 최신 상태, TTL 180초 | Flink → 추천 API | 구현됨 | ✅ 유지 |

## 목차

1. [서비스 개요](#1-서비스-개요)
2. [기능과 화면](#2-기능과-화면)
3. [데이터 설계](#3-데이터-설계)
4. [데이터 처리와 서비스 구성](#4-데이터-처리와-서비스-구성)
5. [API 명세](#5-api-명세)
6. [구현 계획과 결정 기록](#6-구현-계획과-결정-기록)
7. [부록: 화면 와이어프레임](#7-부록-화면-와이어프레임)
8. [저장소 구조와 실행](#8-저장소-구조와-실행)

---

## 1. 서비스 개요

### 1.1 한 줄 소개

**여유**는 출퇴근길 지하철 이용자가 목표 도착 시각을 입력하면, 실제 운행 시간표·실시간 열차 위치·과거 지연 이력으로 **제시간에 도착할 수 있는 가장 늦은 열차와 여유 있는 열차**를 추천한다.

### 1.2 대표 사용자

| 항목 | 내용 |
|---|---|
| 누구 | 경기 북서부(대곡)에서 강남권(역삼)으로 지하철로 출근하는 28세 직장인 |
| 언제 | 평일 아침 집을 나서기 30분 전, 휴대폰으로 |
| 왜 여는가 | 09:00 출근인데, 환승(GTX-A·3호선·2호선)마다 연결 열차를 놓치거나 열차가 늦는 날이 있어서 매일 "몇 분 열차를 타야 하는지" 감으로 정한다 |
| 지금 쓰는 것 | 지도 앱의 경로 검색. 시간표 기준 소요 시간만 보여 주고, 오늘 지연이나 평소 그 시간대 지연은 반영하지 않는다 |

### 1.3 해결할 문제

- **불편**: 같은 열차를 타도 도착 시각이 매일 달라서, 늦지 않으려면 감으로 10~20분 일찍 나선다.
- **원인**: 기존 앱은 시간표 기준 경로와 예정 시각만 보여 준다. 실제로는 열차 지연이 생기고, 환승할 때 연결 열차를 놓치면 다음 열차까지 기다려야 한다.
- **데이터로 풀 수 있는 이유**: 서울시가 수도권 19개 노선의 실시간 열차 위치를 제공하고, 공식 열차별 시간표가 있다. 둘을 열차번호로 짝지으면 **역마다 실제로 몇 초 늦었는지**를 매일 쌓을 수 있다.

### 1.4 문제 정의

> **출퇴근길 지하철 이용자**가 **목표 시각까지 도착해야 할 때** **시간표만으로는 오늘 실제로 늦지 않을 열차를 알 수 없어 감으로 일찍 출발**하므로, **실시간 열차 위치와 열차별 공식 시간표를 모아 역별 실제 지연을 계산**하고, **목표 시각에 맞는 가장 늦은 승차 열차와 여유 있는 승차 열차**를 제공한다.

| 점검 | 결과 |
|---|---|
| 대표 사용자를 한 명으로 좁혔나 | ✅ 평일 출근하는 지하철 환승 이용자 |
| 데이터로 풀 수 있나 | ✅ 지연 = 실제 도착(위치 API) − 예정 도착(시간표). 1~8호선 매칭률 96% (2026-11-11 데이터, 11/12 확인) |
| 데이터를 지금 받을 수 있고 계속 갱신되나 | ✅ 2026-11-12부터 EC2에서 평일 출퇴근 시간에 자동 수집 중 |
| 화면에서 무엇을 보여 주나 | ✅ 추천 열차·승차 시각·예상 도착·환승 여유·지연 근거·노선도 위 실시간 열차 |

### 1.5 주요 기능

1. **출발 시각 추천**: 출발역·도착역·목표 도착 시각 → 권장 열차 / 가장 늦은 열차 / 가장 빠른 도착 / 환승 적은 경로
2. **실시간 반영**: 지금 달리는 열차의 지연을 그 열차의 남은 구간에 반영해 30초마다 다시 계산
3. **과거 지연 반영**: 같은 노선·역·방향·요일·시간대의 최근 30일 지연 통계를 시간표에 더해 계산
4. **비슷한 날 보정** 🔶: 오늘 아침 지연 패턴과 가장 비슷한 과거 날을 pgvector로 찾아, 실시간 관측이 없는 뒤 구간의 지연을 그날 값으로 보정
5. **노선도**: 19개 노선 지도에서 역 선택, 추천 경로 강조, 실시간 열차 위치 표시
6. **지연 리포트** 🔶: 노선·역·시간대별 지연 추이(최근 7일·30일), 일 리포트 PDF
7. **역·리포트 검색** 🔶: 역명·별칭·초성, "2호선 강남 퇴근" 같은 리포트 검색과 검색어 강조
8. **AI 출근 비서** 🔶: "내일 9시까지 역삼" 같은 문장으로 추천을 받고, 추천 이유를 근거 자료와 함께 설명

### 1.6 시연 목표와 순서

구현 후 이 순서대로 동작하는지를 완성 기준으로 쓴다.

| 순서 | 사용자가 하는 일 | 화면 | 보이는 데이터 결과 | 데이터 출처 (기술) |
|---|---|---|---|---|
| 1 | 메인에서 출발 `대곡`, 도착 `역삼`, 목표 `2시간 뒤` 입력 | 메인(입력) | 역 자동완성 목록 | 역 색인 (Elasticsearch) |
| 2 | "실제 열차로 경로 찾기" | 메인(결과) | 권장·가장 늦은·빠른 도착 카드: 승차 시각, 열차번호·방면, 예상 도착, 도착 여유, 환승별 대기 | 추천 계산 (Django: 시간표 + Redis 실시간 + 지연 통계) |
| 3 | 결과 카드 펼치기 | 메인(결과 상세) | 구간별 "실시간 반영 / 비슷한 날 / 과거 평균 / 시간표 기준" 표시, 반영된 지연 초 | Redis (Flink가 씀), `delay_stats`, pgvector |
| 4 | 노선도 보기 | 메인(노선도) | 선택 경로 강조, 경로 위 지금 달리는 열차 | Redis 최신 위치 (Kafka → Flink) |
| 5 | 30초 기다리기 | 메인(결과) | 추천 열차가 바뀌면 "업데이트됨" 안내 | 재계산 |
| 6 | 🔶 지연 리포트 열기, "2호선 강남 퇴근" 검색 | 지연 리포트 | 강남역 평일 08시 최근 7일 평균 지연 그래프, 강조된 검색 결과, PDF 내려받기 | Airflow + Spark 일 배치, HDFS, Elasticsearch |
| 7 | 🔶 AI에게 "내일 9시까지 역삼 가려면?" | AI 비서 | 추천 열차와 "왜 이 열차인지" 설명 + 근거 | Agent → 추천 API, RAG(pgvector) 근거 |

### 1.7 타당성 검토

| 구분 | 검토 내용 | 결과 |
|---|---|---|
| **데이터** | 실시간 위치 API: 활용사례 등록으로 하루 1,000건 제한 해제. 11/17 하루 14,006건 성공, 한도 오류 0건 | ✅ 가능 |
| | 열차별 시간표: 1~8호선 공공데이터포털 API(매일), 코레일 5개 노선 공식 XLSX, 전국도시철도운행정보 표준데이터 XLSX(9호선 등, 12/15), KRIC API | ✅ 가능 (노선별 차이는 3.1) |
| | 과거 위치 이력은 제공되지 않음 → 2026-11-10부터 직접 쌓은 데이터만 사용 | ✅ 확인 (한계로 명시) |
| | 이용 조건(라이선스·출처 표시) | ❓ 미확인 → 각 데이터셋 페이지의 이용허락 범위를 발표 전 확인 |
| **기술** | 수집(Python 수집기) · 서비스 원본(PostgreSQL 16) · 실시간(Kafka → Python 처리기 → Redis) · 추천(경로 탐색 엔진) | ✅ 구현 |
| | Flink, Django + Vue로 전환 / Airflow + Spark, Elasticsearch, HDFS, pgvector, RAG·Agent 신규 | 🔄🔶 역할은 4장에서 정함 |
| | 서버 자원: EC2 m7i-flex.large 한 대 (CPU 2, 메모리 7.6GB, 스왑 2GB, 디스크 100GB) | ✅ 수집·스트림·PostgreSQL 운영 중. 과제 스택 전체는 Spark를 배치 때만 켜고 Flink가 기존 Python 처리를 대체하면 들어감(상시 약 5.9GB ❓) → 4.4 |
| **비용** | AWS 크레딧으로 운영: m7i-flex.large(약 $0.12/시간) + EBS gp3 100GB + 탄력적 IP ≈ 하루 약 $3.3, 발표일까지 약 $30. 12/15 기준 크레딧 $118.37 남음 | ✅ 가능. 인스턴스 유형 변경은 측정 후 필요할 때만 (4.4 운영 규칙) |
| | AI API: 수집 데이터 1건당 호출 0회. 사용자 질문 1건당 약 2회 호출 | 🔶 단가 ❓ 미확인 → 4.6 계산식 |
| **일정** | 수집·추천·스트림·웹은 구현됨. 남은 일은 스택 전환, 배치·검색·AI와 검증 | 🔶 6장 일정. 발표일 ❓ 미확인 |

---

## 2. 기능과 화면

### 2.1 기능 목록과 우선순위 (MoSCoW)

| ID | 기능 | 우선순위 | 상태 | 담당 | 기술 |
|---|---|---|---|---|---|
| F-01 | 실시간 열차 위치 수집 (19개 노선, 15초) | Must | ✅ (Kafka 직접 전송 🔄) | A | Python 수집기, Kafka |
| F-02 | 공식 시간표 수집·적재 (API·XLSX·표준데이터·KRIC) | Must | ✅ | A | Python, PostgreSQL |
| F-03 | 역 도착 판정과 지연 계산 (관측 구간 상·하한) | Must | ✅ (Flink 이전 🔄) | B | Flink |
| F-04 | 실시간 처리: Kafka → Flink → Redis·PostgreSQL | Must | ✅ Python 처리기 / 🔄 Flink | A | Kafka, Flink, Redis |
| F-05 | 출발 시각 추천 API와 결과 화면 | Must | ✅ (Django + Vue 이전 🔄) | B | Django, Vue |
| F-06 | 노선도: 역 선택·경로 강조·실시간 열차 | Must | ✅ (Vue 이전 🔄) | A | Vue |
| F-07 | 과거 지연(최근 30일)을 추천에 반영 | Must | ✅ 스트림 API가 5분마다 집계 / 🔶 `delay_stats` 읽기 | B | PostgreSQL |
| F-08 | 일 배치 지연 통계 집계 + 일 리포트 PDF + 장기 보관 | Must | 🔶 (`delay_stats` 표·로컬 Parquet만 있음) | B | Airflow, Spark, HDFS |
| F-09 | 데이터 상태 패널 (노선별 최근 수집·공백) | Should | ✅ | A | Django |
| F-10 | 지연 리포트 화면 (기간 추이) | Should | 🔶 | B | Vue, Spark 결과 |
| F-11 | 역·리포트 검색 (역명·별칭·초성, 형태소, 강조) | Should | 🔶 (현재 브라우저 내 목록 검색) | A | Elasticsearch |
| F-12 | AI 출근 비서: Agent(자연어 → 추천), RAG(추천 이유 설명) | Should | 🔶 | B | RAG·Agent, pgvector |
| F-13 | 비슷한 날 보정 (지연 패턴 벡터 유사도) | Should | 🔶 | B | pgvector, Spark |
| F-14 | 예측 모델 (LightGBM P50/P95) | Could | 🔶 | B | Spark |
| F-15 | 지연 급증 알림 | Could | 🔶 | A | Flink |
| W-01 | 실시간 승강장 혼잡도 기반 탑승 실패 예측 | Won't | 공개 실측 데이터 없음. 현재는 "앞 열차 0~2대 보냄" 사용자 시나리오로만 제공 | — | — |
| W-02 | 집↔역 도보 시간 | Won't | 출발 시각은 승강장 승차 기준 | — | — |
| W-03 | 버스 등 다른 교통수단, 회원·로그인 | Won't | 범위 밖 | — | — |

### 2.2 Must 기능의 사용자 스토리와 수용 조건

**F-01 실시간 위치 수집**

> As a 서비스 운영자 / I want 출퇴근 시간에 19개 노선의 열차 위치를 빠짐없이 쌓고 / so that 실시간 추천과 지연 이력의 원천이 끊기지 않는다.

- [ ] 평일 06:30~09:30, 17:30~20:30에 노선마다 15초 목표로 호출하고, 그 밖의 시간·주말에는 호출하지 않는다.
- [ ] 노선별 하루 첫·마지막 호출이 06:30~09:29, 17:30~20:29 근처이고 60초 넘는 공백은 `gaps`에 남는다.
- [ ] 서버 재부팅·오류 종료 후 10초 안에 자동으로 다시 수집한다.
- [ ] **데이터 반영**: 응답은 받는 즉시 원문 파일에 저장되고, 행 단위로 Kafka `subway.positions.raw.v1`에 들어간다. 🔄 Kafka가 응답하지 않으면 로컬 대기열 파일에 쌓았다가 다시 보낸다(수집은 멈추지 않는다).

**F-02 시간표 수집·적재**

> As a 서비스 운영자 / I want 노선마다 열차번호가 붙은 공식 시간표를 그 날짜에 맞게 갖추고 / so that 실제 도착과 짝지어 지연을 계산한다.

- [ ] 1~8호선은 매일 공공데이터포털에서 그날 시간표를 받는다.
- [ ] 코레일 5개 노선은 공식 XLSX, 9호선·공항철도·신분당·우이신설·신림선은 표준데이터 XLSX를 시행일·평일/휴일별로 한 번 적재하고, 날짜에 맞는 최신 판을 자동으로 고른다.
- [ ] `--status`에서 노선·요일 유형·시행일별 열차 수를 확인할 수 있다.
- [ ] **데이터 반영**: API 시간표는 수집 시작 직후, XLSX는 적재 즉시. 적재 후 그날 관측을 다시 계산한다.

**F-03 지연 계산**

> As a 서비스 운영자 / I want 실제 도착과 시간표를 열차번호로 짝지어 지연을 계산하고 / so that 추천과 통계가 실제 운행을 근거로 한다.

- [ ] 열차가 "도착" 상태로 바뀐 첫 관측을 도착으로 기록하고, 직전 관측 시각과의 간격(최대 90초)을 상·하한으로 남긴다.
- [ ] 정확한 열차번호 → 코레일 K 표기·2호선 첫 자리·회차 연계번호 순으로 짝짓고, 번호를 바꿔 찾은 짝은 종착역 일치·20분 이내만 인정한다. 방향 칸이 없는 표준데이터 시간표는 같은 열차번호 + 같은 역 + 같은 종착역으로 짝짓는다.
- [ ] 짝짓지 못한 경우 지연을 0으로 채우지 않고 사유(`unmatched_timetable`, `direction_mismatch` 등)를 남긴다.
- [ ] 🔄 **Flink 전환 기준**: 같은 날짜의 Kafka 위치를 다시 흘렸을 때 Flink가 만든 `arrivals`·`delays`가 기존 Python 계산(`derive.py`)과 행 단위로 같다(차이는 사유와 함께 보고).
- [ ] **데이터 반영**: 새 도착은 관측 후 수 초 안에 PostgreSQL과 Redis에 기록된다.

**F-04 실시간 처리**

> As a 사용자 / I want 지금 늦게 오는 열차가 추천에 바로 반영되고 / so that 오늘의 운행 상황으로 판단한다.

- [ ] 수집된 위치가 Kafka 토픽에 들어가고, Flink 작업이 열차별 상태(직전 관측)를 키 상태로 들고 도착·지연을 계산해 Redis와 PostgreSQL에 쓴다.
- [ ] 90초보다 오래된 관측, 순서가 뒤바뀐 관측, 중복 관측은 최신 상태로 쓰지 않는다.
- [ ] Flink 재시작 시 체크포인트(상태 + Kafka 오프셋)에서 이어서 처리하고, PostgreSQL에는 `event_id` 기준 upsert라 다시 써도 중복이 생기지 않는다.
- [ ] 실시간 묶음을 읽지 못하면 웹은 "시간표 기준" 안내와 함께 계속 동작한다.
- [ ] **데이터 반영**: 위치 관측부터 추천 반영까지 60초 이내 (❓ 측정 전).

**F-05 출발 시각 추천**

> As a 출근하는 지하철 이용자 / I want 목표 도착 시각을 넣으면 탈 열차와 승차 시각을 받고 / so that 감으로 일찍 나서지 않고 제시간에 도착한다.

- [ ] 출발역·도착역·목표 시각(현재 이후 7일 이내)을 넣으면 3초 안에 결과가 나온다.
- [ ] 결과마다 승차 시각, 노선·열차번호·방면(급행 여부), 예상 도착, 도착 여유(분), 환승별 대기 시간이 보인다.
- [ ] 권장(도착 여유 반영) / 가장 늦은 / 가장 빠른 도착 / 환승 적은 경로를 탭으로 비교한다.
- [ ] 구간마다 계산 근거(`live_projection` 실시간 반영, `similar_day` 비슷한 날 🔶, `historical_average` 과거 평균, `timetable` 시간표 기준)가 표시된다.
- [ ] 화면을 열어 두면 30초마다 다시 계산하고, 추천이 바뀌면 안내가 뜬다.
- [ ] 도착 불가능, 시간표 없음, 실시간 연결 실패를 각각 다른 문구로 안내한다.
- [ ] 🔄 **Django 전환 기준**: 같은 입력에 대해 Django API 응답이 기존 `server.py`(12/19 삭제) 응답과 같다(경로 탐색 코드 `planner.py`는 그대로 가져다 쓴다).
- [ ] **데이터 반영**: 실시간 지연은 관측 후 90초 안에만 쓰고, 과거 통계는 최근 30일·표본 2건 이상만 쓴다.

**F-06 노선도**

> As a 사용자 / I want 노선도에서 역을 누르고 추천 경로를 지도에서 보고 / so that 어느 노선으로 어디서 갈아타는지 한눈에 안다.

- [ ] 19개 노선, 566개 역이 그려지고, 역을 눌러 출발·도착을 지정한다.
- [ ] 선택한 추천 경로만 진하게, 나머지는 흐리게 표시한다.
- [ ] 실시간 열차는 최근 관측만 표시하고, 오래된 관측은 흐리게 표시한다.
- [ ] 🔄 Vue 컴포넌트(`NetworkMap`)로 옮겨도 기존 화면과 같은 동작을 한다.

**F-07 과거 지연 반영**

> As a 사용자 / I want 평소 그 시간대에 늦는 구간을 미리 반영하고 / so that 실시간 정보가 없는 먼 시각에도 현실적인 추천을 받는다.

- [ ] 노선·역·방향·요일·시간대별 최근 30일 평균 지연(−120~1200초 범위만)을 시간표에 더한다.
- [ ] 표본이 2건 미만인 칸은 쓰지 않고 시간표 기준으로 표시한다.
- [ ] **데이터 반영**: 🔶 일 배치(평일 21:00)가 `delay_stats`를 채운 뒤 다음 추천부터 반영. 현재는 스트림 API가 뒤에서 5분마다 `delays`를 직접 집계한다(12/15).

**F-08 일 배치 집계·리포트·장기 보관**

> As a 팀 / I want 매일 수집이 끝나면 지연 통계와 리포트를 미리 만들고 원본을 날짜별로 보관하고 / so that 웹은 미리 만든 결과만 읽고, 언제든 과거 날짜를 다시 계산한다.

- [ ] 평일 20:30 수집 종료 후 21:00에 Airflow DAG가 실행되어, Spark가 그날 지연을 시간대별로 집계해 `delay_stats`에 쓴다.
- [ ] 같은 날짜를 다시 실행하면 그 날짜 결과만 덮어쓴다.
- [ ] 위치·도착·지연을 HDFS `/subway/.../date=YYYY-MM-DD/` Parquet로 보관하고, 보관이 확인된 날짜의 위치 원본은 PostgreSQL에서 지운다(최근 며칠만 유지).
- [ ] 그날 요약(노선별 매칭률, 지연 상위 구간, 시간대별 평균) PDF를 만들어 HDFS `/subway/reports/`에 둔다.
- [ ] 배치 실패 시 전날 통계를 계속 쓰고, 상태 패널에 "통계 갱신 실패(날짜)"를 표시한다.

### 2.3 비기능 요구사항

| 구분 | 기준 | 현재 |
|---|---|---|
| **최신성** | 실시간 위치: 원천 관측 후 90초 이내만 "실시간"으로 표시 / 추천 재계산 30초 / 과거 통계: 다음 날 반영 | ✅ 90초·30초 구현. 일 배치 🔶 |
| **신뢰성** | 같은 관측은 `event_id`(날짜·노선·원문 SHA-256)로 한 번만 저장(PostgreSQL `ON CONFLICT`). Flink는 체크포인트로 상태·오프셋을 함께 복구. 수집기는 systemd로 실패 시 10초 후 재시작. 수집 공백은 `gaps`에 기록 | ✅ (Flink 체크포인트 🔶) |
| **보안** | 인증키·DB 비밀번호는 서버 `.env`(권한 600)에만 둔다. Git·브라우저·로그에 키 없음(응답 원문도 키를 가림). PostgreSQL·Redis·Kafka·ES·HDFS는 내부망에만 바인딩, 외부에는 Django(Nginx 뒤)만 공개. SSH는 지정 IP만 허용 | ✅ 지금 구성요소(PostgreSQL·Redis·Kafka)는 127.0.0.1 바인딩. 외부 공개는 nginx(HTTPS, Let's Encrypt) → Django 하나, 고정 주소 `https://yeoyu-subway.duckdns.org` (12/22) |
| **확장성** | 노선 추가 = 설정 한 줄. 시간표는 출처별 테이블(`timetable`, `static_timetable`, `kric_timetable`)로 분리하고 시행일·요일 유형으로 선택. Kafka 파티션 = 열차 키, Flink 병렬도로 확장. 장기 보관은 날짜 파티션 | ✅ |
| **성능** | 추천 API p95 2초 이내(동시 10명, 캐시 준비 상태). 일 배치 30분 이내 | ❓ 미측정 → 6장 검증 항목 |
| **호출 예산** | 서울시 API 하루 상한 35,000건(수집 약 27,540 + 웹 조회 + 재시도) | ✅ 상한 구현. 실제 사용량 ❓ 확인 필요 |

### 2.4 사용자 흐름

```mermaid
flowchart LR
    A[메인: 출발·도착·목표 시각 입력] -->|경로 찾기| B{결과 있음?}
    B -->|예| C[결과 카드: 권장·가장 늦은·빠른·환승 적은]
    B -->|도착 불가| D[안내: 목표 시각을 늦추거나 다음 열차 제시]
    B -->|입력 오류| A
    C --> E[노선도: 경로 강조 + 실시간 열차]
    C -->|30초마다| C
    C --> F[🔶 지연 리포트: 구간·시간대 추이, PDF]
    A -.->|🔶 문장 입력| G[🔶 AI 비서]
    G --> C
```

### 2.5 화면 목록

모든 화면은 🔄 Vue 3 단일 페이지 앱(Vue Router)으로 옮긴다. 경로: `/`(메인), `/reports`(지연 리포트), `/assistant`(AI 비서).

| 화면 | 사용자 동작 | 표시 값 | 값의 출처 | 이동 | 로딩 / 결과 없음 / 오류 |
|---|---|---|---|---|---|
| **메인 · 입력** ✅🔄 | 역 검색·선택, 출발/도착 교환, 목표 시각, 도착 여유(0·3·5·10분), 최대 환승(1~4), 혼잡 시나리오(0~2대 보냄), 환승시간 직접 입력 | 역 자동완성 | 🔶 역 색인(`GET /api/stations`), 장애 시 노선도 역 목록(`GET /api/network`) | 결과 | 로딩: 버튼 "계산 중" / 결과 없음: "일치하는 역이 없어요" / 오류: "노선도를 불러오지 못했습니다" + 다시 시도 |
| **메인 · 결과** ✅🔄 | 탭 전환, 카드 펼치기, 30초 자동 갱신 | 승차 시각, 열차번호·방면·급행, 예상 도착, 도착 여유, 환승 대기, 구간별 계산 근거와 지연 초, 정보 기준 시각, 경고 | 추천: `POST /api/recommendations` (시간표 + Redis 실시간 지연 + `delay_stats` + 🔶 비슷한 날) | 노선도, 리포트 | 로딩: 스켈레톤 / 결과 없음: `status=unreachable` "목표 시각까지 도착할 수 있는 열차가 없어요. 가장 빠른 도착은 HH:MM" · `no_data` "이 구간 시간표가 없어요" / 오류: 400 문구 그대로, 그 외 "잠시 후 다시 시도" |
| **메인 · 노선도** ✅🔄 | 역 클릭(출발/도착 모드), 확대·축소, 노선 필터 | 노선·역, 선택 경로, 실시간 열차 점 | 원본: 노선도 데이터 / 실시간: Redis 최신 위치(`GET /api/live/trains`) | 결과 | 로딩: 회색 지도 / 결과 없음: "지금 운행 정보가 없어요(수집 시간 밖)" / 오류: 열차 점 숨기고 "실시간 위치 연결 실패" |
| **데이터 상태 패널** ✅🔄 | 펼치기 | 노선별 최근 수집 시각, 수집일, 마지막 배치 결과 | PostgreSQL 요약(`GET /api/collector`) | — | 오류: "수집 서버에 연결하지 못했습니다" |
| **지연 리포트** 🔶 | 노선·역·방향 선택, 기간(7일/30일), 시간대, 리포트 검색, PDF 내려받기 | 시간대별 평균·P90 지연, 표본 수, 일별 추이, 강조된 검색 결과 | 집계: `delay_stats`(Spark), 추이: HDFS mart, 검색: ES `delay_reports` | 메인 | 결과 없음: "표본이 부족해요(2건 미만)" / 오류: 503 "통계를 불러오지 못했어요" |
| **AI 비서** 🔶 | 문장 입력, 후속 질문 | 해석된 출발·도착·시각, 추천 카드, 설명과 근거 링크 | Agent(역 검색·추천·통계 도구 호출) + RAG(pgvector `knowledge_chunks`) | 결과 | 로딩: "추천을 찾는 중" / 결과 없음: "역을 찾지 못했어요. 역 이름을 다시 알려 주세요" / 오류: 503 "AI 응답이 지연돼요. 직접 검색을 이용해 주세요" |

---

## 3. 데이터 설계

### 3.1 데이터 소스와 샘플 확인 결과

| # | 소스 | 수집 방법 | 받는 것 | 상태 |
|---|---|---|---|---|
| S1 | 서울 열린데이터광장 **실시간 열차 위치** (`realtimePosition`, OA-12601) | Open API, 노선별 15초 | 열차번호, 역, 방향, 상태(진입·도착·출발), 종착역, 급행, 원천 수신 시각 | ✅ 수집 중 |
| S2 | 서울 열린데이터광장 **실시간 도착정보 일괄** (`realtimeStationArrival/ALL`, OA-15799) | Open API, 120초(이력) / 웹 조회 시 15초 캐시 | 역별 다음 열차, 도착 예정 초(`barvlDt`), 생성 시각 | ✅ 수집 중 |
| S3 | 공공데이터포털 **서울교통공사 열차시간표** (`B553766/schedule/getTrainSch`) | Open API, 하루 1회 | 1~8호선 열차번호별 역 도착·출발 예정 | ✅ 수집 중 |
| S4 | 코레일 **전동열차 시각표 XLSX** (경의중앙·경춘·서해·수인분당·경강) | 공식 파일 수동 적재 (`--load-timetable`) | 열차번호별 역 도착·출발, 평일/휴일, 시행일 | ✅ 적재 기능 구현 |
| S5 | 국가철도공단 **전국도시철도운행정보 표준데이터 XLSX** | 공식 파일 수동 적재 (`--load-standard-timetable`) | 9호선·공항철도·신분당·우이신설·신림선 등 열차별 정차역·시각, 기점·종점 (방향 칸 없음) | ✅ 적재 기능 구현 (12/15), 노선별 매칭률 ❓ `scripts/check_lines.py`로 확인 |
| S6 | 국가철도공단 **KRIC 열차별 운행시각표** (`subwayTimetable` 등) | Open API, 하루 스냅샷 (예산 2,000회) | 7개 노선 시간표 | ✅ 수집. 방향 필드 없음 → 지연 계산에는 미사용 |
| S7 | 공공데이터포털 **환승역 거리·소요시간** CSV (15044419) | 공식 파일 | 환승역별 최단 이동 시간 145행 | ✅ 웹 경로 계산에 사용 |
| S8 | 노선도 역·노선·좌표 (`services/web/metro_source.json`) | 공식 자료 기반 정리 | 19개 노선, 566개 역, 별칭 | ✅ |

**샘플 확인 결과** (항목마다 기획에 주는 영향 포함)

| 확인 항목 | S1 실시간 위치 | S2 도착정보 | S3 시간표 API | S4 코레일 XLSX | S5 표준데이터 | S6 KRIC |
|---|---|---|---|---|---|---|
| **접근·호출 제한** → 수집 주기 | 인증키. 기본 하루 1,000건 → 활용사례 등록(11/11)으로 해제. 11/17 14,006건 성공, 오류 0 ✅ | S1과 같은 키·예산 ✅ | 인증키. 개발계정 하루 10,000건 ❓(계정 화면 미확인) | 없음 (파일) ✅ | 없음 (파일) ✅ | 별도 키. 로컬 예산 2,000회/일 ✅ |
| **갱신 주기** → 화면 최신성 | 같은 열차 값 변화 간격 중앙값 40초, 48%가 30초 안에 연달아 바뀜(11/11 실측) → 15초 수집 ✅ | 요청 시점 기준 생성 ✅ | 개정·임시 시간표 때만 바뀜. 매일 받아 그날 기준 ✅ | 개정 시 새 파일 ✅ | 반기 갱신(2026-06-30 파일) ✅ | 매일 스냅샷 ✅ |
| **데이터 양** → 발표 시점 누적량 | 하루 약 40만 행(30초, 11/16~18 실측). 11/24부터 15초 → 약 80만 행 ❓ 추정 | 1회 약 3,021행. 하루 약 50만 행 ❓ 추정 | 하루 약 14.6만 행 ✅ | 약 5.6만 행 ✅ | ❓ 적재 결과 기록 필요 | ❓ |
| **항목과 결측** → 보여 줄 항목 | 원천 시각 없거나 90초 이상 오래된 행 → `quality=stale`, 도착 판정 제외 ✅ | `barvlDt=0`은 도착 확정이 아님 ✅ | 출발역 도착시각·종착역 출발시각 비어 있음 ✅ | 역명 줄임 → 정식 역명 31개 변환 ✅ | **방향 없음** → 종착역으로 짝지음. 공항철도는 출발 시각만 ✅ | **방향 없음** ✅ |
| **식별자** → 중복 판단 | 저장 키 = SHA-256(날짜, 노선, 원문 행) ✅ | SHA-256(날짜, 원문 행) ✅ | (운행일, 노선, 열차번호, 역, 방향) ✅ | 파일 SHA-256 + 시트·열차·순번 ✅ | 열차번호 숫자만(앞 글자·0 제거), 같은 노선·요일에서 겹치면 제외 ✅ | (수집일, 노선, 요일코드, 열차번호, 역) ✅ |
| **시각·시간대** → 날짜 기준 | KST → `timestamptz`로 저장. 운행일 = 수집 시각의 KST 날짜 ✅ | 같음 ✅ | `HHMMSS`, 자정 넘으면 24~29시 ✅ | 자정 넘으면 `24:10:00` ✅ | 분 단위 ✅ | ❓ |
| **이용 조건** → 화면 표시 범위 | ❓ 화면 하단에 출처 표기 예정 | ❓ | ❓ | ❓ | ❓ | ❓ |
| **지난 데이터** → 초기 적재 | **과거 이력 제공 없음.** 2026-11-10 퇴근부터 직접 쌓음 ✅ | 같음 ✅ | 당일 기준만 ✅ | 시행일 이후 ✅ | 시행일 이후 ✅ | 당일 ✅ |

**노선별 지원 수준** (지연 계산은 열차번호가 붙은 시간표가 있어야 가능)

| 노선 | 실시간 위치 | 지연 계산 | 근거 |
|---|---|---|---|
| 1~8호선 | ✅ | ✅ | S3 |
| 경의중앙선, 경춘선, 서해선, 수인분당선, 경강선 | ✅ | ✅ | S4 (+S5) |
| 9호선, 공항철도, 신분당선, 우이신설선, 신림선 | ✅ | ✅ 구현 (12/15), 매칭률 ❓ | S5, 종착역 매칭 |
| GTX-A | ✅ | ❌ | 시간표 원천 미확보 |

### 3.2 원본 데이터와 가공 데이터

| 구분 | 데이터 | 저장 항목 | 식별자 | 시각 | 중복 판단 | 생성 시점 (기술) |
|---|---|---|---|---|---|---|
| 원본 | API 응답 원문 | 요청 대상, 요청·수신 시각, HTTP 상태, 응답 본문(키 가림) | 파일 경로 | 수신 시각 | — | 매 호출 (수집기) |
| 원본 | Kafka `subway.positions.raw.v1` | 위치 행 + `event_id` | `event_id` | 원천 시각 | 소비 쪽에서 `event_id`로 | 매 호출 (수집기 → Kafka) 🔄 |
| 원본 | `positions` | 노선, 열차번호, 역, 방향, 상태, 종착역, 품질, 원문 행 | `event_id` | `observed_at`(원천), `collected_at`(수집) | `ON CONFLICT DO NOTHING` | Flink 싱크 🔄 (지금은 수집기가 직접) |
| 원본 | `arrival_samples` | 역, 열차번호, 방향, 도착코드, 도착예정 초 | `event_id` | 원천·수집 | 같음 | 120초 |
| 원본 | `timetable` / `static_timetable` / `kric_timetable` | 열차번호, 역, 방향(표준데이터는 `*`), 종착역, 예정 도착·출발 | 출처별 `event_id` | 운행일 또는 시행일 | 같음 | 하루 1회 / 적재 시 |
| 가공 | `arrivals` | 역 도착 관측, 직전 관측 시각(하한), 품질 | `event_id` | 관측 시각 | 같음 | Flink, 관측 즉시 🔄 |
| 가공 | `delays` | 예정 시각, 지연 상한·하한(초), 매칭 상태·방법 | `arrival_id` | 운행일 | 다시 계산하면 덮어씀 | Flink, 관측 즉시 🔄 |
| 가공 | Redis `subway:live:v1:*` | 열차별 최신 위치·검증된 지연 | 해시(날짜·노선·방향·열차번호) | 원천 시각 | 원천 시각이 같거나 이전이면 무시 | Flink, TTL 180초 🔄 |
| 가공 | `delay_stats` | 노선·역·방향·요일·시간대별 평균·P50·P90·P95, 표본 수 | 아래 ERD | 집계 기준일 | 같은 기준일 덮어씀 | Spark, 평일 21:00 🔶 (표는 ✅) |
| 가공 🔶 | `day_profiles` (pgvector) | 하루 × 세션(출근·퇴근)의 노선·시간대별 지연 벡터 | (날짜, 세션) | 운행일 | 덮어씀 | Spark, 평일 21:00 |
| 가공 🔶 | `knowledge_chunks` (pgvector) | 계산 기준 문서·통계 요약 문단 + 임베딩 | 문서 경로 + 문단 번호 | 작성일 | 덮어씀 | Airflow, 문서 변경·일 배치 후 |
| 가공 🔶 | ES 색인 `stations`, `delay_reports` | 3.4 | 문서 ID | — | 문서 ID로 덮어씀 | 배포 시 / 일 배치 후 |
| 가공 🔶 | 일 리포트 PDF | 노선별 매칭률, 지연 상위 구간, 시간대별 평균 | 날짜 | 운행일 | 덮어씀 | Spark 결과 → Airflow |
| 가공 | 추천 결과 | 응답으로만 반환, 저장 안 함 | — | `as_of` | — | 요청 시 (Django) |

### 3.3 저장 구조: ERD (서비스 원본 DB, PostgreSQL 16 + pgvector)

서비스 원본은 PostgreSQL 16이다(12/15 SQLite에서 전환, 정의는 [`sql/postgres/schema.sql`](sql/postgres/schema.sql)). 시각은 `timestamptz`, 운행일은 `date`, 원문은 `jsonb`. 🔶 표시 테이블은 새로 만든다.

```mermaid
erDiagram
    positions ||--o| arrivals : "도착 판정 (Flink)"
    arrivals ||--o| delays : "지연 계산 (Flink)"
    timetable |o--o{ delays : "timetable_event_id"
    static_timetable |o--o{ delays : "timetable_event_id"
    delays }o--|| delay_stats : "일 배치 집계 (Spark)"
    delays }o--|| day_profiles : "일 배치 벡터화 (Spark)"
    reference_files ||--o{ reference_rows : "sha256"

    positions {
        BIGINT id "순번"
        TEXT event_id PK "SHA-256(날짜,노선,원문)"
        DATE date_kst "운행일"
        TEXT dow "MON~SUN"
        TEXT session "morning|evening"
        TIMESTAMPTZ collected_at "수집 시각"
        TIMESTAMPTZ observed_at "원천 시각"
        TEXT line
        TEXT train_no
        TEXT station_name
        TEXT direction "0 상행·내선 1 하행·외선"
        TEXT train_status "0 진입 1 도착 2 출발"
        TEXT destination "종착역"
        TEXT quality "fresh|stale_or_missing_time"
        JSONB payload "원문 행"
    }
    arrivals {
        TEXT event_id PK
        TEXT position_event_id FK
        DATE date_kst
        TEXT line
        TEXT train_no
        TEXT station_name
        TEXT direction
        TIMESTAMPTZ observed_at "도착 관측 상한"
        TIMESTAMPTZ lower_bound_at "직전 관측 하한"
        TEXT quality "bounded_observation|left_censored"
    }
    timetable {
        TEXT event_id PK
        DATE fetched_date "운행일"
        TEXT line
        TEXT train_no
        TEXT station_name
        TEXT direction
        TEXT day_type "평일|주말|공휴일"
        TEXT arrival_time "HH:MM:SS, 24~29시 허용"
        TEXT departure_time
    }
    static_timetable {
        TEXT event_id PK
        TEXT source_sha256 "원본 파일"
        DATE valid_from "시행일"
        TEXT day_type "평일|휴일"
        TEXT line
        TEXT train_no
        TEXT station_name
        TEXT direction "표준데이터는 *"
        TEXT arrival_time
        TEXT departure_time
    }
    delays {
        TEXT arrival_id PK "FK arrivals.event_id"
        DATE date_kst
        TEXT line
        TEXT train_no
        TEXT station_name
        TIMESTAMPTZ scheduled_at
        DOUBLE delay_seconds "상한"
        DOUBLE lower_delay_seconds "하한"
        TEXT match_status
        TEXT match_method "exact|korail_k_number|line2_first_digit|linked_trainno|destination"
        TEXT timetable_event_id FK
    }
    delay_stats {
        DATE stat_date PK "집계 기준일"
        SMALLINT window_days PK "7|30"
        TEXT line PK
        TEXT station_name PK
        TEXT direction PK
        TEXT dow PK "MON~FRI|WEEKDAY"
        SMALLINT hour PK "6-9, 17-20"
        DOUBLE mean_seconds
        DOUBLE p50_seconds
        DOUBLE p90_seconds
        DOUBLE p95_seconds
        INTEGER samples
        TIMESTAMPTZ computed_at "ES 증분 색인 기준"
    }
    day_profiles {
        DATE date_kst PK
        TEXT session PK "morning|evening"
        VECTOR embedding "노선x시간대 지연 (차원 ❓ 확정 필요)"
        INTEGER samples
        TIMESTAMPTZ computed_at
    }
    knowledge_chunks {
        TEXT chunk_id PK "문서 경로#문단"
        TEXT doc_kind "계산 기준|데이터 출처|통계 요약"
        TEXT body
        VECTOR embedding "임베딩 모델 차원"
        TIMESTAMPTZ updated_at
    }
    reference_files {
        TEXT sha256 PK
        TEXT dataset
        TEXT file_name
        INTEGER row_count
    }
    reference_rows {
        TEXT sha256 PK "FK"
        INTEGER row_no PK
        JSONB payload
    }
```

운영 테이블(`requests` 호출 기록·예산, `gaps` 수집 공백, `checkpoints` 진행 위치, `kric_timetable`, `arrival_samples`)은 ERD에서 생략했다.

**pgvector 사용 방식** 🔶

| 표 | 벡터 만드는 법 | 질의 | 결과가 쓰이는 곳 |
|---|---|---|---|
| `day_profiles` | 하루 × 세션마다 (노선 × 15분 구간) 평균 지연을 고정 순서로 늘어놓고 표준화한 벡터. 관측 없는 칸은 0이 아니라 그 칸의 30일 평균으로 채우고 `samples`로 신뢰도 표시 | 오늘 지금까지 관측한 앞부분 구간으로 만든 벡터와 코사인 거리 가까운 과거 날 k=5 (`ORDER BY embedding <=> $1 LIMIT 5`) | 추천: 실시간 관측이 없는 뒤 구간 지연 = 비슷한 5일의 같은 구간 지연 중앙값 (`basis=similar_day`). 리포트: "오늘과 비슷했던 날" |
| `knowledge_chunks` | 문서 문단을 임베딩 API로 변환 | 질문 임베딩과 가까운 문단 k=4 | AI 비서 답변의 근거와 인용 |

### 3.4 검색 색인 (Elasticsearch) 🔶

검색엔진은 Elasticsearch(단일 노드, 한국어 형태소 분석기 nori)다. 의미 유사도 검색은 pgvector가 맡고, ES는 **키워드·형태소·초성 검색과 검색어 강조**를 맡는다. 색인 2개를 둔다.

| 색인 | 용도 (화면) | 문서 ID | text (검색) | keyword (필터) | date (기간) | 동기화 기준 | 삭제 처리 |
|---|---|---|---|---|---|---|---|
| `stations` | 역 검색·자동완성 (메인 입력, AI 비서의 역 찾기) | 노선도 역 ID (`st0222`) | 역명, 별칭, 초성(`ㄱㄴ`) | 노선 ID, 환승역 여부 | — | 노선도 데이터 변경 시 전체 재색인 | 새 색인을 만든 뒤 별칭(alias) 교체, 옛 색인 삭제 |
| `delay_reports` | 지연 리포트 검색 ("2호선 강남 퇴근"), 검색어 강조 | `stat_date|window|line|station|direction|dow|hour` | 노선명, 역명, 요약 문장 | 노선, 방향, 요일, 시간대 | `stat_date` | **바뀐 행만**: Logstash JDBC 입력이 `delay_stats.computed_at > 마지막 실행 시각`인 행을 읽어 upsert (또는 Airflow 마지막 작업) | 90일 지난 문서는 기간 조건으로 삭제 |

### 3.5 장기 보관 (HDFS) 🔄

PostgreSQL에는 최근 며칠의 위치·도착정보 원본만 두고, 전체 기간은 HDFS의 날짜 파티션 Parquet로 보관한다. 12/15부터 같은 구조를 로컬 `data/archive/<표>/date=YYYY-MM-DD/<표>.parquet`(zstd)로 만들고 있으므로, 경로 접두어만 HDFS로 바꾼다. 파티션 이름은 기존 코드와 같은 `date=`를 쓴다.

| 경로 | 내용 | 날짜 기준 | 형식 | 같은 날짜를 다시 만들 때 | 읽는 곳 |
|---|---|---|---|---|---|
| `/subway/raw/positions/date=YYYY-MM-DD/` | 위치 원본 | 운행일 (KST) | Parquet (zstd) | 파티션 통째로 덮어쓰기 | 재처리, 모델 학습, Flink 재생 검증 |
| `/subway/raw/arrival_samples/date=YYYY-MM-DD/` | 도착정보 원본 | 운행일 | Parquet | 덮어쓰기 | 검증 |
| `/subway/curated/arrivals/date=YYYY-MM-DD/` | 도착 관측 | 운행일 | Parquet | 덮어쓰기 | Spark 집계 |
| `/subway/curated/delays/date=YYYY-MM-DD/` | 지연 | 운행일 | Parquet | 덮어쓰기 | Spark 집계, 리포트 |
| `/subway/mart/delay_stats/stat_date=YYYY-MM-DD/` | 집계 결과 | 집계 기준일 | Parquet | 덮어쓰기 | 기간 추이, `delay_stats` 적재 |
| `/subway/reports/date=YYYY-MM-DD/daily.pdf` | 일 리포트 | 운행일 | PDF | 덮어쓰기 | 리포트 화면 내려받기 |

API 응답 원문은 지금처럼 서버 로컬 디스크의 `data/raw/date=…/dow=…/<데이터셋>/*.json.gz`로 남겨, Parquet를 잘못 만들었을 때 원문에서 다시 만든다.

### 3.6 누락·실패 시 처리

| 상황 | 처리 | 화면 표시 |
|---|---|---|
| API 호출 실패 (네트워크·5xx) | 2초·4초 간격으로 최대 3번 재시도 → 실패 시 `gaps`에 구간 기록. 다음 회차는 정상 진행 | 상태 패널에 노선별 마지막 수집 시각 |
| 호출 한도·인증 오류 | 그날 해당 공급자 호출 중단, 다음 날 KST 0시에 재개 | "실시간 수집 중단, 시간표 기준" |
| Kafka 연결 실패 🔶 | 수집기는 로컬 대기열 파일에 쌓고 계속 수집, 연결되면 순서대로 다시 보냄 | 실시간 지연이 늦게 반영됨 |
| Flink 작업 중단 🔶 | 마지막 체크포인트에서 재시작. Kafka 보관 기간 안이면 빠진 위치를 다시 처리 | Redis TTL이 지나면 "시간표 기준" |
| 원천 시각 없음·90초 초과 | 원문은 저장, `quality=stale`, 도착·지연 계산에서 제외 | 해당 열차 실시간 미반영 |
| 첫 관측이 이미 도착 상태 | `left_censored`로 저장, 지연 확정 안 함 | — |
| 시간표와 짝 없음·모호함 | 지연 NULL + 사유(`unmatched_timetable`, `ambiguous_timetable`, `direction_mismatch`, `destination_mismatch`, `unverified_large_delay`) | 그 구간은 "시간표 기준" |
| 웹 제공 지연이 −120초 미만·1200초 초과 | 다른 회차 오매칭 가능성 → 실시간 추천에 쓰지 않음 (DB에는 남김) | — |
| 수집 시간 밖·주말 | 수집 없음 → 실시간 없음 | "지금은 수집 시간 밖이에요. 시간표·과거 평균 기준" |
| 일 배치 실패 🔶 | 전날 `delay_stats` 계속 사용, Airflow 재시도 후 다음 실행에서 그 날짜 재처리 | "통계 갱신 실패(날짜)" |
| 데이터가 없는 날(주말·장애) 🔶 | 집계·벡터를 만들지 않음(0으로 채우지 않음). 기간 추이에서 빈 날로 표시 | 그래프에 빈칸 |

---

## 4. 데이터 처리와 서비스 구성

### 4.1 처리 방식

| 결과 | 방식 | 기술 | 주기 | 판단 근거 (최신성 기준) |
|---|---|---|---|---|
| 열차 최신 위치 | 실시간 | 수집기 → Kafka → Flink → Redis | 15초 | 지금 달리는 열차는 90초가 지나면 의미 없음 |
| 도착 판정·지연 | 실시간 | Flink (열차별 키 상태) → PostgreSQL·Redis | 관측 즉시 | 오늘의 지연을 바로 다음 구간 예측에 써야 함 |
| 과거 지연 통계 | 정기 🔶 | Airflow → Spark → `delay_stats` | 평일 21:00 (수집 종료 30분 후) | 하루 단위로 충분, 30일치 계산이 무거움 |
| 비슷한 날 벡터 | 정기 🔶 | Spark → pgvector `day_profiles` | 평일 21:00 | 하루가 끝나야 그날 패턴이 완성됨 |
| 장기 보관·일 리포트 | 정기 🔶 | Spark → HDFS, PDF | 평일 21:00 | 하루 단위 |
| 검색 색인 갱신 | 정기 🔶 | Logstash(또는 Airflow) → Elasticsearch | 배포 시(역), 일 배치 후(리포트) | 바뀐 행만 |
| 시간표 | 정기 | 수집기 → PostgreSQL | 하루 1회 / 개정 시 | 시간표는 개정 때만 바뀜 |
| 추천 | 요청 시 | Django (경로 탐색 엔진) | 사용자 요청, 화면에서 30초마다 | 계산 재료(시간표·지연·통계·벡터)는 미리 저장된 것만 읽음 |
| AI 답변 🔶 | 요청 시 | Django → Agent → 추천 API·ES·pgvector·LLM | 사용자 질문 | — |

### 4.2 저장소 역할

| 저장소 | 담는 데이터 | 기준 키 | 쓰는 시점 | 읽는 기능 | 여기 둔 이유 |
|---|---|---|---|---|---|
| 원문 파일 (`data/raw`) | API 응답 원문 | 수신 시각 경로 | 매 호출 | 재처리 | 가공이 틀려도 원문에서 다시 만들기 위해 |
| Kafka | 위치·도착정보 이벤트 | 운행일·노선·방향·열차번호 | 수집 즉시 | Flink | 수집과 처리를 분리, 처리기가 멈춰도 수집은 계속, 재시작 시 이어서 처리 |
| PostgreSQL | 위치(최근분)·도착·지연·시간표·호출 기록·통계 | `event_id` | Flink 싱크, 수집기(시간표), Spark(통계) | Django API, Spark 입력 | 트랜잭션·upsert로 중복 방지, 웹이 읽는 정답 원본 |
| pgvector (같은 PostgreSQL) | 하루 지연 패턴 벡터, 지식 문단 임베딩 | (날짜, 세션), 문단 ID | 일 배치, 문서 갱신 | 추천(비슷한 날), AI 비서(RAG) | 원본과 같은 DB라 조인·트랜잭션이 쉬움, 별도 벡터 DB 불필요 |
| Redis | 열차별 최신 상태·실시간 지연 | 열차 해시 | Flink | Django 추천 API | 최신값만 빠르게, TTL로 오래된 값 자동 삭제 |
| HDFS | 전체 기간 원본·가공·집계·리포트 | `date` 파티션 | 일 배치 | Spark 집계·추이, 모델 학습 | 기간 집계를 PostgreSQL 밖에서, 컬럼 압축 |
| Elasticsearch | 역·리포트 문서 | 문서 ID | 배포·일 배치 후 | 역 검색, 리포트 검색 | 한국어 형태소·초성 검색, 검색어 강조 |
| 웹 시간표 캐시 (`services/web/data`) | 운행일별 열차 운행 묶음 | 운행일 | 동기화 스크립트 | 추천 엔진 | 요청마다 DB 조회 없이 경로 탐색 |

### 4.3 가공 데이터 계보

화면이 읽는 결과마다 `입력 → 처리 → 주기 → 저장 → 실패 시`를 한 줄로 적는다.

| 화면 값 | 입력 | 처리 | 주기 | 저장 | 실패 시 |
|---|---|---|---|---|---|
| 추천 열차·승차 시각·예상 도착 | 웹 시간표 캐시 + Redis 실시간 지연 + `delay_stats` + 🔶 `day_profiles` + 환승시간 CSV | Django가 `planner.recommend` 호출: 정방향(빠른 도착)·역방향(늦은 출발·여유) 경로 탐색 | 요청 시, 화면 30초 | 저장 안 함(응답) | 실시간 → 비슷한 날 → 과거 평균 → 시간표 순으로 대체 + 경고 |
| 구간 지연 초·근거 | Redis 검증 지연 / 비슷한 날 중앙값 / `delay_stats` | 실시간: 같은 운행의 후속 구간에 유지 / 비슷한 날: pgvector k=5 / 과거: 역·시간대 평균 | 실시간 90초 유효 / 통계·벡터 하루 | Redis / PostgreSQL | `basis=timetable` |
| 실시간 열차 점 | S1 위치 | 수집기 → Kafka → Flink → Redis | 15초 | Redis (TTL 180초) | 점 숨김 + 안내 |
| 실시간 지연·`delays` 이력 | Kafka 위치 + 시간표 | Flink: 열차별 직전 관측 상태로 도착 판정 → 시간표 브로드캐스트 상태와 짝짓기 → −120~1200초만 Redis에 | 관측 즉시 | Redis, PostgreSQL | 체크포인트에서 재시작 |
| 지연 리포트 🔶 | HDFS `curated/delays` | Spark: 노선·역·방향·요일·시간대별 평균·P50·P90·P95·표본 수 | 평일 21:00 | `delay_stats`, HDFS mart, ES `delay_reports`, PDF | 전날 결과 유지, 재실행 시 같은 날짜 덮어씀 |
| 역 검색 결과 🔶 | 노선도 역 데이터 | 초성·별칭 필드 생성 후 색인 | 배포 시 | ES `stations` | 브라우저 내 목록 검색으로 대체(현재 방식) |
| AI 답변 🔶 | 사용자 문장 + 추천 API 결과 + `knowledge_chunks` + `delay_stats` | Agent: 역 찾기(ES) → 추천 호출 → 근거 검색(pgvector) → 답변 생성(LLM) | 요청 시 | 저장 안 함 | 503 + 직접 검색 안내 |
| 데이터 상태 패널 | `positions`, `requests`, Airflow 실행 결과 | 노선별 최근 수집 시각 요약 | 30초 캐시 | 응답 | "연결 실패" |

### 4.4 서비스 구성도

```mermaid
flowchart LR
    subgraph SRC[외부 데이터]
        P[서울시 실시간 위치<br/>19개 노선]
        AR[서울시 도착정보 일괄]
        TT[시간표<br/>공공데이터포털·코레일·표준데이터·KRIC]
    end

    subgraph EC2[EC2 m7i-flex.large 한 대 · CPU 2 · 메모리 7.6GB · 디스크 100GB]
        subgraph ALWAYS[상시 실행]
            COL[수집기 · systemd<br/>평일 06:30~09:30·17:30~20:30]
            RAW[(원문 파일<br/>data/raw)]
            K[[Kafka<br/>positions·arrivals]]
            FL[Flink<br/>도착 판정·지연 계산]
            PG[(PostgreSQL + pgvector<br/>서비스 원본·통계·벡터)]
            R[(Redis<br/>최신 상태 TTL 180초)]
            HDFS[(HDFS<br/>date 파티션 Parquet·PDF)]
            ES[(Elasticsearch<br/>stations·delay_reports)]
            AF[Airflow<br/>평일 21:00]
            DJ[Django REST API<br/>추천 엔진·Agent]
            VUE[Vue 3 웹 화면<br/>빌드 파일]
        end
        subgraph BATCH[배치 때만 · 21:00 이후]
            SPARK[Spark 로컬 모드<br/>집계·벡터·리포트]
        end
    end

    LLM[외부 LLM·임베딩 API]
    USER[사용자 브라우저]

    P -->|15초| COL
    AR -->|120초| COL
    TT -->|하루 1회·개정 시| COL
    COL --> RAW
    COL -->|위치·도착 이벤트| K
    COL -->|시간표| PG
    K --> FL
    FL -->|positions·arrivals·delays| PG
    FL -->|최신 위치·검증 지연| R

    AF -->|21:00 켜고·끝나면 끔| SPARK
    PG -->|그날 원본·가공| SPARK
    SPARK --> HDFS
    HDFS --> SPARK
    SPARK -->|delay_stats·day_profiles| PG
    PG -->|바뀐 delay_stats| ES

    USER --> VUE
    VUE -->|REST| DJ
    DJ --> R
    DJ --> PG
    DJ --> ES
    DJ --> HDFS
    DJ --> LLM
```

**무거운 계산(지연 매칭·통계·벡터)은 미리 저장하고, 웹 API는 저장된 결과만 읽는다.** 추천 계산과 AI 답변만 요청 시 수행한다.

**서버 한 대에 올리고 시간대를 나눈다 (12-17 결정).** 수집기와 과제 스택 전체를 지금 EC2 한 대(m7i-flex.large)에 둔다. 수집기는 지금처럼 systemd로, 나머지는 Docker Compose로 띄운다. 인스턴스를 올리지 않고 아래 세 가지 조건으로 메모리를 맞춘다.

1. **Flink가 기존 Python 처리를 대체한다.** 지금의 스트림 소비자(`stream_pipeline.py consume`)와 수집기 안의 지연 처리 프로세스(재계산 중 측정 약 1.85GB)를 끄고 그 자리에 Flink를 올린다. 둘을 함께 돌리는 것은 결과를 비교하는 전환 기간에만, 메모리를 지켜보며 한다.
2. **Spark는 수집이 끝난 뒤 배치 때만 켠다.** Airflow가 평일 21:00에 Spark 작업을 실행하고, 끝나면 내려간다. 수집 시간(출퇴근)에는 Spark가 없다.
3. **컨테이너마다 메모리 상한을 건다** (`mem_limit`). 어떤 구성요소가 넘쳐도 수집기와 PostgreSQL이 밀려나지 않게 한다.

**메모리 배분** (❓ 최소 설정 기준 추정. 하나씩 올리며 `free -h`·`docker stats`로 측정해 이 표를 실측으로 바꾼다)

| 구성요소 | 실행 방식 | 상시 | 21:00 배치 때 | 설정 |
|---|---|---|---|---|
| OS·기타 | — | 0.5GB | 0.5GB | |
| 수집기 (API 호출) | systemd | 0.2GB | 0.2GB | 지연 처리는 Flink로 넘긴다 |
| PostgreSQL + pgvector | Docker | 1.0GB | 1.0GB | `shared_buffers` 640MB (지금 값) |
| Kafka | Docker | 0.3GB | 0.3GB | 상한 600MB (지금 값) |
| Redis | Docker | 0.1GB | 0.1GB | 상한 96MB (지금 값) |
| Flink | Docker | 1.2GB | 1.2GB | JobManager·TaskManager 한 프로세스, PyFlink |
| Elasticsearch | Docker | 0.8GB | 0.8GB | 단일 노드, 힙 384~512MB, nori |
| HDFS | Docker | 0.6GB | 0.6GB | NameNode·DataNode, 복제 1, 작은 힙 |
| Airflow | Docker | 1.0GB | 1.0GB | LocalExecutor, 메타DB는 기존 PostgreSQL의 별도 DB |
| Django (+ Vue 빌드 파일) | Docker | 0.2GB | 0.2GB | |
| Spark | Docker (배치 때만) | — | 1.2GB | 로컬 모드, driver 메모리 1GB |
| **합계** | | **약 5.9GB** | **약 7.1GB** | 스왑 2GB가 완충 |

**운영 규칙**

- 수집 시간(평일 06:30~09:30, 17:30~20:30)에는 Spark 작업과 대량 재계산을 하지 않는다. CPU가 2개뿐이라 Flink·Elasticsearch와 겹치면 처리가 늦어진다.
- 측정한 사용량이 상시 6.5GB를 넘거나, 수집 시간에 스왑이 계속 늘면 인스턴스를 올리는 것을 다시 검토한다 (예: 16GB급, 비용 약 2배 ❓). 바꿀 때는 수집 시간 밖에 한다.
- 디스크(100GB): 새 도커 이미지에 약 6GB, HDFS에 Parquet 사본이 들어간다. 12-17 기준 86% 사용 중이라 옛 SQLite(29GB)와 CSV 내보내기(22GB)를 먼저 정리하고, 매일 약 1.1GB씩 쌓이는 CSV 내보내기는 줄인다. 85%를 넘으면 정리한다.
- 외부에는 Django(웹)만 공개하고 Kafka·PostgreSQL·Redis·Elasticsearch·HDFS·Airflow 웹 화면은 127.0.0.1에만 묶는다. Airflow·Flink 웹 화면은 SSH 터널로 본다.

**Flink 작업 구성** 🔄

| 단계 | 연산자 | 상태 | 기존 코드에서 가져오는 것 |
|---|---|---|---|
| 1 | Kafka 소스 `subway.positions.raw.v1` | 오프셋 (체크포인트) | `kafka_stream.py`의 메시지 형식 |
| 2 | 원천 시각·중복·오래된 관측 걸러냄 | 열차별 마지막 원천 시각 | `stream_state.py` 규칙 |
| 3 | `keyBy(운행일, 노선, 방향, 열차번호)` → 도착 판정 (진입·도착·출발 상태 분류) | 열차별 직전 관측 | `derive.py` 도착 규칙 |
| 4 | 시간표와 짝짓기 → 지연 계산, 매칭 방법·사유 분류 | 그날 시간표 (브로드캐스트 상태, 시간표 변경 시 갱신) | `derive.DelayMatcher` |
| 5 | 싱크: PostgreSQL(JDBC upsert), Redis(최신 상태) | — | `storage.py` 스키마, `stream_state.py` 키 |

PyFlink로 작성해 Python 규칙(`derive.py`)을 그대로 import한다. 전환 중에는 기존 Python 소비자와 Flink를 같은 Kafka 토픽에 다른 consumer group으로 붙여 결과를 비교한다. 이 비교는 메모리를 더 쓰므로 수집 시간 밖에 지난 데이터를 다시 흘려 하고, 결과가 같다고 확인되면 기존 Python 처리를 끈다.

### 4.5 실패·재처리 기준

| 상황 | 기준 |
|---|---|
| 같은 데이터가 다시 들어옴 | `event_id`로 무시(`INSERT … ON CONFLICT DO NOTHING`). Redis는 원천 시각이 같거나 이전이면 무시 |
| 가공 실패 | 원본은 이미 저장됨. 지연은 NULL + 사유로 두고, 시간표가 보강되면 그날 관측을 다시 계산 |
| Flink 재시작 | 체크포인트(키 상태 + Kafka 오프셋)부터 이어서. 싱크가 upsert라 다시 써도 결과 같음 |
| 배치 재실행 🔶 | 같은 `stat_date` 파티션과 `delay_stats`·`day_profiles` 행을 덮어씀 |
| 데이터가 없는 날 🔶 | 결과를 만들지 않음 (0으로 채우지 않음) |
| 과거 날짜 재계산 | HDFS `raw/positions`를 Kafka 재생 토픽으로 흘려 Flink로 다시 계산하거나, `python collector.py --export YYYY-MM-DD` |

### 4.6 데이터 양과 비용

**데이터 양** (실측 ✅ / 추정 ❓)

| 항목 | 값 | 근거 |
|---|---|---|
| 초기 적재 | 학교 PC 이력: 위치 55,788행, 지연 11,644행 (11/10~12 오전) | ✅ 11/12 확인 |
| 하루 위치 (19노선·30초) | 약 40만 행 | ✅ 11/16~18 실측 |
| 하루 위치 (19노선·15초, 11/24~) | 약 80만 행 | ❓ 추정, 실측 필요 |
| 하루 서울시 API 호출 | 약 27,540건 + 웹 조회 | 계산 ✅ / 실측 ❓ |
| 수집 기간 | 2026-11-10 ~ 발표일, 평일만 (11/13부터) | 평일 약 25일 ❓ 발표일에 따라 |
| 누적 위치 | ≈ **1,000만 행 이상** | ❓ 추정 |
| 디스크 | 100GB 중 82GB 사용(86%), PostgreSQL 12GB, CSV 내보내기 22GB, 옛 SQLite 29GB. 하루 약 2GB 증가(CSV 약 1.1GB) | ✅ 12/17 확인. SQLite·CSV 정리 필요 (4.4 운영 규칙) |

**AI 비용** 🔶

- 수집 데이터 1건당 AI 호출: **0회** (AI는 데이터 가공에 쓰지 않는다)
- 사용자 질문 1건당: Agent 판단 1회 + 답변 생성 1회 = **2회** (도구 호출 결과를 넣어 다시 부름) + 질문 임베딩 1회
- 하루 비용 = 하루 질문 수 × 2 × (입력 토큰 × 입력 단가 + 출력 토큰 × 출력 단가) + 임베딩 비용
- 가정: 시연·테스트 하루 100질문, 호출당 입력 3,000·출력 500토큰 → 하루 약 70만 토큰
- 단가 ❓ 미확인: 사용할 모델·제공처(교육용 API 제공 여부 포함)를 정한 뒤 이 식으로 계산한다.
- RAG 임베딩: `knowledge_chunks` 문단 수 × 1회(문서 갱신 시)

**끊긴 곳 확인 방법** (단계별 건수 대조)

| 단계 | 확인 | 방법 |
|---|---|---|
| 수집 | 날짜별 노선 수, 출퇴근 첫·마지막 호출, 성공 건수, 한도 오류 | `python collector.py --status` |
| Kafka | 토픽 끝 오프셋 vs 수집기 전송 건수 | `kafka-consumer-groups --describe` |
| Flink | 체크포인트 성공·지연, consumer lag | Flink 웹 UI |
| 도착·지연 | 노선별 도착 건수, 매칭률, 매칭 방법, 지연 분포 | `python scripts/check_day.py YYYY-MM-DD`, `scripts/check_lines.py` |
| 🔶 배치 | 그날 `delays` 건수 = HDFS Parquet 건수, `delay_stats` 행 수, 표본 2건 미만 칸 수 | Airflow 작업 로그에 세 숫자 기록 |
| 🔶 검색 | `delay_stats` 행 수 = ES `delay_reports` 문서 수 (그날) | Airflow 마지막 작업 |

---

## 5. API 명세

### 5.1 공통 규칙

- 현재 Django JSON API는 기존 경로를 유지한다. `GET /api/health`, `/api/network`, `/api/collector`, `POST /api/recommendations`, `/api/trip/update`를 제공한다. 아직 Django REST Framework나 나머지 통계·검색·비서 API는 연결하지 않았다.
- URL은 대상(명사), 동작은 HTTP 메서드. 응답은 `application/json; charset=utf-8`, `Cache-Control: no-store`.
- 시각은 모두 **ISO 8601 + KST 오프셋** (`2026-12-18T08:13:00+09:00`).
- ID: 역 `station_id`는 노선도 ID 문자열(`st0222` = 강남), 노선 `line_id`는 문자열(`2`, `SB`, `GTX-A`).
- 같은 값은 같은 이름: `board_at`(승차), `arrive_at`(도착), `delay_seconds`(지연, 양수=늦음), `basis`(계산 근거).
- 상태 코드

| 코드 | 언제 | 본문 |
|---|---|---|
| 200 | 성공. 결과가 없으면 빈 목록 또는 `status` 값으로 구분 | 결과 |
| 400 | 잘못된 입력 (역 없음, 시각 범위 밖 등) | `{"error": {"code": "INVALID_INPUT", "message": "…", "field": "deadline"}}` |
| 404 | 없는 경로·없는 리소스 | `{"error": {"code": "NOT_FOUND", "message": "요청한 API가 없습니다."}}` |
| 503 | 검색엔진·AI API·DB 같은 구성요소 장애로 결과를 만들 수 없음 | `{"error": {"code": "UPSTREAM_UNAVAILABLE", "message": "…", "component": "search"}}` |

> 현재 구현의 오류 본문은 `{"error": "메시지"}` 문자열이다. 오류 형식 통일과 DRF 전환은 후속 작업이다(화면 문구는 그대로).

**추천 API에서 실시간 연결이 끊긴 경우는 503이 아니다.** 시간표 기준 결과는 여전히 유효하므로 200으로 주고 `live.available=false`와 경고를 함께 보낸다.

### 5.2 API 목록

| 메서드 | 경로 | 기능(화면) | 조회하는 데이터 | 최신성 | 상태 |
|---|---|---|---|---|---|
| GET | `/api/health` | 서버 상태 | — | 요청 시 | ✅🔄 |
| GET | `/api/network` | 노선도·역 목록 (메인) | 노선도 데이터 | 배포 시 | ✅🔄 |
| POST | `/api/recommendations` | 출발 시각 추천 (메인 결과) | 웹 시간표 캐시, Redis, `delay_stats`, 🔶 `day_profiles`, 환승 CSV | 실시간 90초 / 통계 하루 | ✅🔄 |
| GET | `/api/live/trains?line=` | 노선도 실시간 열차 점 | Redis | 실시간 90초 | 🔶 (현재 내부 `/snapshot`) |
| GET | `/api/collector` | 데이터 상태 패널 | PostgreSQL `positions`·`requests` 요약, Airflow 마지막 실행 | 30초 캐시 | ✅🔄 |
| GET | `/api/stations?q=&line=` | 역 검색 (메인 입력·AI) | ES `stations` | 배포 시 | 🔶 |
| GET | `/api/delay-stats?line=&station_id=&direction=&dow=&window=` | 지연 리포트 | `delay_stats` | 하루 (21:00 배치) | 🔶 |
| GET | `/api/delay-stats/trend?line=&station_id=&hour=&days=` | 지연 리포트 일별 추이 | HDFS mart (Spark 결과) | 하루 | 🔶 |
| GET | `/api/delay-reports/search?q=` | 리포트 검색 (강조 포함) | ES `delay_reports` | 하루 | 🔶 |
| GET | `/api/delay-reports/{date}.pdf` | 일 리포트 내려받기 | HDFS `/subway/reports` | 하루 | 🔶 |
| GET | `/api/similar-days?date=&session=` | 오늘과 비슷한 과거 날 | pgvector `day_profiles` | 하루 / 오늘은 요청 시 | 🔶 |
| POST | `/api/assistant/messages` | AI 비서 | ES `stations`, pgvector `knowledge_chunks`, 추천, LLM | 요청 시 | 🔶 |

메서드가 POST인 추천은 리소스를 만들지 않지만, 입력이 길고(환승시간 직접 입력 최대 100개) 브라우저 주소에 남기지 않기 위해 본문으로 받는다.

### 5.3 핵심 API: 출발 시각 추천 ✅🔄

`POST /api/recommendations`

**요청**

| 필드 | 형식 | 필수 | 범위 | 설명 |
|---|---|---|---|---|
| `origin` | string | ✅ | 노선도 역 ID | 출발역 승강장 |
| `destination` | string | ✅ | 역 ID, 출발과 달라야 함 | 도착역 승강장 |
| `deadline` | string | ✅ | 현재 이후 7일 이내 | 목표 도착 시각 (오프셋 없으면 KST) |
| `safety_minutes` | int | | 0~30, 기본 5 | 권장 경로의 도착 여유 |
| `transfer_extra_minutes` | int | | 0~20, 기본 2 | 공식 환승시간에 더할 여유 |
| `boarding_seconds` | int | | 0~120, 기본 30 | 승차 여유 |
| `skip_trains` | int | | 0~2, 기본 0 | 혼잡으로 보내는 열차 수(시나리오) |
| `max_transfers` | int | | 0~4, 기본 3 | 최대 환승 |
| `allow_transfer` | bool | | 기본 true | false면 직통만 |
| `transfer_overrides` | object | | 최대 100개, 값 0~3600초 | `"역ID:내리는노선:타는노선"` → 이동 초 |

```json
{
  "origin": "st0208",
  "destination": "st0222",
  "deadline": "2026-12-18T09:00:00+09:00",
  "safety_minutes": 5,
  "transfer_extra_minutes": 2,
  "boarding_seconds": 30,
  "skip_trains": 0,
  "max_transfers": 3,
  "allow_transfer": true,
  "transfer_overrides": {}
}
```

**응답 200 (결과 있음)** — 실제 응답 구조와 같고, 값은 형식 설명을 위한 예시다.

```json
{
  "mode": "realtime_timetable",
  "status": "ok",
  "as_of": "2026-12-18T07:55:12+09:00",
  "deadline": "2026-12-18T09:00:00+09:00",
  "origin": "st0208",
  "destination": "st0222",
  "safety_minutes": 5,
  "recommended": {
    "board_at": "2026-12-18T08:21:30+09:00",
    "arrive_at": "2026-12-18T08:51:00+09:00",
    "duration_minutes": 30,
    "slack_minutes": 9,
    "transfers": 0,
    "live_legs": 1,
    "legs": [
      {
        "line_id": "2",
        "train_no": "2241",
        "train_label": "2241 · 일반",
        "express": false,
        "direction_label": "성수 방면",
        "origin": "st0208",
        "destination": "st0222",
        "board_at": "2026-12-18T08:21:30+09:00",
        "arrive_at": "2026-12-18T08:51:00+09:00",
        "scheduled_board_at": "2026-12-18T08:20:00+09:00",
        "scheduled_arrive_at": "2026-12-18T08:49:30+09:00",
        "delay_seconds": 90,
        "basis": "live_projection",
        "observed_at": "2026-12-18T07:54:40+09:00",
        "stop_stations": ["st0208", "st0209", "st0210"]
      }
    ],
    "transfer_details": []
  },
  "latest": { "board_at": "2026-12-18T08:27:30+09:00", "arrive_at": "2026-12-18T08:57:00+09:00", "slack_minutes": 3, "transfers": 0, "legs": [] },
  "earliest": { "board_at": "2026-12-18T07:58:00+09:00", "arrive_at": "2026-12-18T08:27:30+09:00", "slack_minutes": 32, "transfers": 0, "legs": [] },
  "fewer_transfers": null,
  "routes": { "fastest": [], "latest": [], "recommended": [] },
  "warnings": [],
  "live": { "available": true, "collected_at": "2026-12-18T07:55:00+09:00", "used_anchors": 14, "matched_trains": 14, "stale": 0 },
  "coverage": { "missing_lines": [], "partial_lines": [] },
  "calculation_ms": 840
}
```

(`stop_stations`는 앞 3개 역만, `latest`·`earliest`의 `legs`와 `routes` 목록은 지면상 생략했다. 각 원소는 `recommended`와 같은 구조다)

`basis` 값: `live_projection`(실시간 반영), `similar_day`(비슷한 날 🔶), `historical_average`(과거 평균), `timetable`(시간표 기준).

**응답 200 (결과 없음)** — 오류가 아니라 상태로 구분한다.

```json
{
  "status": "unreachable",
  "recommended": null,
  "latest": null,
  "earliest": { "board_at": "2026-12-18T08:58:00+09:00", "arrive_at": "2026-12-18T09:27:30+09:00", "transfers": 0, "legs": [] },
  "warnings": [],
  "live": { "available": true }
}
```

| `status` | 의미 | 화면 문구 |
|---|---|---|
| `ok` | 목표 시각 안에 도착하는 경로 있음 | 결과 카드 |
| `unreachable` | 지금 출발해도 목표 시각 안에 못 감 (가장 빠른 도착은 있음) | "목표 시각까지 도착할 수 있는 열차가 없어요. 가장 빠르면 09:27 도착" |
| `no_data` | 해당 운행일·구간의 시간표 없음 | "이 구간의 시간표를 아직 확보하지 못했어요" |

**응답 200 (실시간 연결 실패)** — 결과는 시간표·과거 평균 기준

```json
{
  "status": "ok",
  "live": { "available": false, "collected_at": null, "used_anchors": 0 },
  "warnings": ["실시간 조회 실패: 현재 결과는 실제 시간표 기준입니다."]
}
```

**응답 400**

```json
{ "error": { "code": "INVALID_INPUT", "field": "deadline", "message": "목표 도착 시각은 현재 이후 7일 이내로 설정해 주세요." } }
```

| 입력 문제 | `field` | 메시지 (현재 구현과 같음) |
|---|---|---|
| 목록에 없는 역 | `origin` / `destination` | 출발역과 도착역을 목록에서 선택해 주세요. |
| 같은 역 | `destination` | 출발역과 도착역을 다르게 선택해 주세요. |
| 시각 형식 | `deadline` | 목표 도착 시각을 확인해 주세요. |
| 시각 범위 | `deadline` | 목표 도착 시각은 현재 이후 7일 이내로 설정해 주세요. |
| 정수 범위 | 해당 필드 | 도착 여유: 0~30 사이 정수를 입력해 주세요. |
| 본문 크기 0 또는 16KB 초과 | — | 요청 크기를 확인해 주세요. |

### 5.4 핵심 API: 지연 통계 🔶

`GET /api/delay-stats?line=2&station_id=st0222&direction=1&dow=WEEKDAY&window=7`

**응답 200**

```json
{
  "line_id": "2",
  "station_id": "st0222",
  "station_name": "강남",
  "direction": "1",
  "dow": "WEEKDAY",
  "window_days": 7,
  "stat_date": "2026-12-17",
  "computed_at": "2026-12-17T21:06:41+09:00",
  "items": [
    { "hour": 8, "mean_seconds": 74.2, "p50_seconds": 60, "p90_seconds": 180, "p95_seconds": 240, "samples": 412 },
    { "hour": 18, "mean_seconds": 101.5, "p50_seconds": 90, "p90_seconds": 240, "p95_seconds": 300, "samples": 388 }
  ]
}
```

- 표본 2건 미만 시간대는 목록에서 뺀다. 모두 빠지면 `"items": []` + 200.
- 없는 역 ID: 404 `NOT_FOUND`. 잘못된 `window`(7·30 외): 400.
- 통계 테이블을 읽을 수 없음: 503 `UPSTREAM_UNAVAILABLE` (`component: "stats"`).

### 5.5 핵심 API: 역 검색 🔶

`GET /api/stations?q=ㄱㄴ&line=2`

```json
{
  "query": "ㄱㄴ",
  "items": [
    { "station_id": "st0222", "name": "강남", "line_ids": ["2", "SD"], "aliases": [], "highlight": "<em>강남</em>" },
    { "station_id": "st2732", "name": "강남구청", "line_ids": ["7", "SB"], "aliases": [], "highlight": "<em>강남</em>구청" }
  ]
}
```

- 결과 없음: `"items": []` + 200. `q`가 비었거나 30자 초과: 400.
- 검색엔진 장애: 503 (`component: "search"`). 화면은 브라우저 내 목록 검색으로 대체한다.

### 5.6 핵심 API: AI 비서 🔶

`POST /api/assistant/messages`

```json
{ "message": "내일 9시까지 역삼역 가려면 대곡에서 몇 시 열차 타야 해?", "now": "2026-12-17T22:10:00+09:00" }
```

**Agent 도구**: `search_station(q)` → ES, `recommend(origin, destination, deadline)` → 추천 API, `get_delay_stats(line, station, hour)` → `delay_stats`, `search_knowledge(q)` → pgvector.

**응답 200**

```json
{
  "interpreted": { "origin": "st1953", "destination": "st0221", "deadline": "2026-12-18T09:00:00+09:00" },
  "answer": "내일 08:02 대곡에서 GTX-A를 타고 수서에서 3호선, 교대에서 2호선으로 갈아타면 08:51 역삼 도착 예정이에요(여유 9분). …",
  "recommendation": { "status": "ok", "recommended": { "board_at": "2026-12-18T08:02:00+09:00", "arrive_at": "2026-12-18T08:51:00+09:00", "legs": [] } },
  "citations": [
    { "doc": "services/web/README.md", "snippet": "환승은 공식 최단 이동시간 + 추가 여유 + 승차 여유 30초로 판단한다." },
    { "doc": "delay_stats/2026-12-17|7|2|역삼|1|WEEKDAY|8", "snippet": "2호선 역삼 하행 평일 8시 최근 7일 평균 지연 74초" }
  ]
}
```

- 역을 특정하지 못함: 200 + `"interpreted": null`, `"answer"`에 다시 묻는 문장.
- 빈 메시지·500자 초과: 400.
- LLM·검색엔진 장애 또는 10초 초과: 503 (`component: "ai"` 또는 `"search"`).
- 답변의 시각·열차는 **반드시 추천 API 결과에서만** 가져온다(LLM이 시각을 만들지 않는다).

---

## 6. 구현 계획과 결정 기록

### 6.1 일정 파악

| 항목 | 내용 |
|---|---|
| 구현 기간 | 2026-12-17(스택 정렬) ~ 발표일 ❓ **미확인 — 팀이 채울 것** |
| 발표 전 전체 확인 | 발표 2일 전 (D-2): 시연 순서 1~7 리허설 |
| 데이터가 쌓이는 시간 | 위치·지연은 11/10부터 누적 중 ✅. 지연 리포트 7일 추이와 비슷한 날 벡터는 **배치 첫 실행에서 과거 날짜를 채워** 바로 가능 |
| 외부 조건 | 서울시·공공데이터포털·KRIC 인증키 ✅. AI API 제공처·호출 한도 ❓. 공개 접속 주소 ❓ → D-3까지 결정 |
| 서버 자원 | 지금 EC2(m7i-flex.large) 한 대에 전체 스택을 올린다(12-17 결정, 4.4). 구성요소를 하나씩 올리며 메모리를 측정한다 |

### 6.2 작업 순서와 완료 기준

원칙: **기존 Python 구현을 정답으로 두고, 과제 스택 구현이 같은 결과를 내는지 비교하며 옮긴다.** 앞 단계가 끝나야 뒤 단계를 확인할 수 있으므로 `인프라 → 수집·스트림 → 웹 → 배치·보관 → 검색 → 벡터·AI` 순서로 간다.

| 순서 | 작업 | 담당 | 먼저 끝나야 하는 것 | 완료 기준 |
|---|---|---|---|---|
| 0 | 디스크 정리(옛 SQLite·CSV) 후 `infra/docker-compose.yml` 하나로 Kafka·Flink·PostgreSQL(pgvector)·Redis·ES·HDFS·Airflow 기동, 컨테이너마다 메모리 상한 (Spark는 배치 때만) | A | — | 모든 서비스 health check 통과, 상시 메모리 실측이 4.4 표 안 |
| 1 | 지금 PostgreSQL 컨테이너(pgvector 이미지)를 compose로 옮기고 `CREATE EXTENSION vector` | A | 0 | 수집기·스트림이 그대로 쓰고 `--status` 정상 |
| 2 | 수집기가 Kafka로 직접 전송 (DB→릴레이 제거), Kafka 장애 시 로컬 대기열 | A | 0 | 한 위치 행의 `event_id`가 Kafka → PostgreSQL → Redis에서 모두 확인 |
| 3 | PyFlink 작업: 도착 판정·지연 계산 → PostgreSQL·Redis | A | 2 | 같은 날 재생 시 기존 `derive.py` 결과와 `delays` 일치율 보고(차이는 사유 표시). 그 뒤 Python 소비자·지연 처리 프로세스 종료 |
| 4 | Django API: 기존 API 경로 연결 완료. DRF·오류 형식 통일·기존 응답 회귀 비교 남음 | B | 1 | 같은 요청에 기존 서버와 응답 비교, 5.3의 오류 형식 통일 |
| 5 | Vue 3 + Vite 실행 기반과 화면 영역별 컴포넌트 연결 완료. 상호작용·화면 상태를 Vue로 이전 | A | 4 | 1.6 시연 순서 1~5와 갱신·선택 상태를 Vue 컴포넌트가 관리 |
| 6 | Spark 일 배치: PostgreSQL → HDFS Parquet → `delay_stats` + 일 리포트 PDF, 오래된 위치 원본 정리 | B | 1 | F-08 수용 조건, 같은 날짜 재실행 시 행 수 동일 |
| 7 | Airflow DAG: 평일 21:00 `export_to_hdfs → aggregate_stats → build_day_profiles → render_report → index_reports` | B | 6 | 하루 자동 실행 성공 + 4.6의 대조 숫자 기록 |
| 8 | 추천이 `delay_stats`를 읽도록 전환 (스트림 API의 5분 집계 제거) | B | 6 | 같은 입력에서 추천 결과 동일, 응답 시간 단축 |
| 9 | Elasticsearch: `stations`·`delay_reports` 색인(Logstash 증분) + `/api/stations`, 리포트 검색 | A | 6 | 초성·별칭·형태소 검색과 강조, 장애 시 목록 검색으로 대체 |
| 10 | 지연 리포트 화면 + `/api/delay-stats`, 추이, PDF | A | 7, 9 | 2.5 화면 목록의 표시 값·빈 상태·오류 안내 |
| 11 | pgvector `day_profiles` + 추천 `similar_day` 보정 + `/api/similar-days` | B | 7 | 과거 날짜 재생에서 "비슷한 날 보정"이 "과거 평균"보다 도착 오차가 작은지 보고(작지 않으면 추천에는 끄고 리포트만) |
| 12 | `knowledge_chunks` + AI 비서 (Agent 도구 4개, RAG) | B | 4, 9 | 예시 질문 3개에 추천 API와 같은 시각으로 답하고 근거 2개 이상 표시 |
| 13 | 성능·정확도 검증: 추천 p95, 과거 날짜 재생으로 "추천대로 탔다면 제시간 도착률" | A·B | 8 | 2.3 성능 기준 측정값, 도착률·표본 수 보고 |
| 14 | 시연 리허설 (1.6 순서 1~7) | A·B | 전부 | 순서대로 끊김 없이 동작 |

범위 축소 규칙: 과제 필수 스택(0~10, 12)이 우선이다. 늦어지면 11번(비슷한 날 보정)은 리포트 표시만 남기고 추천 반영은 뺀다. 12번은 Agent만 먼저 만들고 RAG 근거는 `delay_stats` 문장으로 대신한다. 기존 Python 구현은 전환이 검증될 때까지 지우지 않는다.

### 6.3 결정 기록

| 결정일 | 결정 | 근거 | 영향 (화면·API·데이터) |
|---|---|---|---|
| 11-10 | 2호선 하나, 30초 간격으로 수집 시작 | 하루 1,000건 제한 안에서 정밀도 최대(720건) | 데이터: `positions` 시작 |
| 11-11 | 수집 1~8호선, 15초로 확대 | 활용사례 등록으로 제한 해제. 위치 변화 48%가 30초 안에 연달아 발생 | 데이터: 호출 11,520건/일 |
| 11-11 | SK 혼잡도·운행 공지·강수량 제외 | 유료 / 계산에 쓰지 않음 | 화면: 혼잡은 사용자 시나리오로만 |
| 11-12 | 번호 규칙 매칭은 종착역 일치 + 20분 이내만 인정 | 1호선 다른 회차와 59분 오매칭 사례 | 데이터: `match_method`, 매칭률 96% |
| 11-12 | 수집을 학교 PC → AWS EC2(서울)로 이전, systemd 자동 재시작 | 학교 PC가 18:37쯤 꺼져 수집 누락 | 데이터: 수집 공백 해소 |
| 11-13 | 수집 요일 평일만 | 디스크 절약, 출퇴근 서비스 대상 | 화면: 주말은 시간표·평균 기준 |
| 11-13 | 자동 보안 업데이트 시각 06:00 → 12:00 | 06:34 업데이트로 출근 수집 중 재시작 | 데이터: 출근 수집 공백 예방 |
| 11-16 | 실시간 수집 19개 노선으로 확대 | 노선도·실시간 표시에 필요 | 화면: 19개 노선 지도 |
| 11-24 | 코레일 5개 노선 공식 XLSX를 `static_timetable`로 적재 | 공공데이터포털 API는 1~8호선만 | 데이터: 지연 계산 노선 8 → 13 |
| 11-24 | 위치 19개 노선 모두 15초 / 도착정보는 120초 유지 | 정밀도 우선 | 데이터: 호출 약 27,540건/일, 상한 35,000 |
| 11-24 | 지연 계산을 별도 프로세스로 분리 | 수집 중 메모리 증가(최대 613MB) | 데이터: `processing.log` |
| 11-24 | EBS 30GB → 60GB 확장 | 디스크 77% | 비용: 월 약 +2.8달러 |
| 11-27 | KRIC 시간표 수집 추가, 지연 매칭에는 미사용 | 응답에 방향 필드 없음 | 데이터: `kric_timetable` |
| 11-27 | Kafka → Python 처리기 → Redis 실시간 경로 | 기획서 실시간 경로 | API: 내부 `/snapshot` |
| 11-27 | 실시간 추천에는 −120~1200초 지연만 사용 | 큰 값은 다른 회차 오매칭 가능성 | 화면: 근거 `live_projection` |
| 12-08 | 모바일 화면, Netlify 정적 배포 + API 프록시 | 휴대폰 사용 시연 | 화면: 모바일 레이아웃 |
| 12-09 | 추천에 최근 30일 지연 평균 반영 | 실시간이 없는 구간·먼 시각에도 현실적 추정 | 화면: 근거 `historical_average` |
| 12-15 | **SQLite → PostgreSQL 16 전환**, 오래된 위치·도착정보 원본은 날짜별 Parquet 보관 | 동시 읽기·쓰기(스트림 API 스레드 문제), 과제 스택 | 데이터: `sql/postgres/schema.sql`, `data/archive/` |
| 12-15 | 표준데이터 시간표 적재, 방향 대신 종착역으로 짝짓기 | 9호선·공항철도·신분당·우이신설·신림선 시간표 확보 | 데이터: 지연 계산 노선 13 → 18 |
| 12-15 | 과거 지연 집계를 스트림 API 뒤에서 5분마다 계산 | 집계에 수십 초 걸려 요청이 기다림 | API: `/snapshot` 응답 시간 |
| 12-17 | **과제 기술 스택으로 정렬**: Python 처리기 → Flink, 표준 라이브러리 웹 → Django + Vue, 로컬 Parquet → HDFS, 신규 Airflow + Spark·Elasticsearch·pgvector·RAG·Agent | 최종 프로젝트 요구 스택 | 전 구간. 계산 규칙은 유지, 결과 일치로 전환 검증 |
| 12-17 | pgvector는 "비슷한 날 찾기"와 RAG 근거에, Elasticsearch는 키워드·형태소 검색에 쓴다 | 지하철 데이터에서 임베딩 유사도가 의미 있는 곳은 하루 지연 패턴 비교. 역 검색은 형태소·초성이 핵심 | 데이터: `day_profiles`, `knowledge_chunks` |
| 12-17 | 지금 EC2(m7i-flex.large, 7.6GB) 한 대에 전체 스택. Flink가 기존 Python 처리를 대체하고 Spark는 21:00 배치 때만, 컨테이너마다 메모리 상한 | 최소 설정 추정 상시 약 5.9GB·배치 때 약 7.1GB로 들어감. 인스턴스 비용 2배를 피함 | 구성: 서버 1대(4.4). 측정 후 넘치면 인스턴스 변경 재검토 |

### 6.4 결정이 필요한 항목

| 항목 | 선택지 | 정할 사람·시점 |
|---|---|---|
| 발표일과 리허설 날짜 | — | 팀, 즉시 |
| 인스턴스 유형 변경 | 4.4 메모리 표를 실측으로 채운 뒤, 상시 6.5GB를 넘거나 수집 시간에 스왑이 계속 늘면 16GB급으로 변경 검토 (비용 약 2배 ❓) | 팀, 측정 후 |
| AI API 제공처·모델·임베딩 모델 | 교육 과정 제공 API 여부 확인 후 결정 (임베딩 차원이 `knowledge_chunks` 스키마를 정함) | B |
| `day_profiles` 벡터 정의 | 15분 구간 × 노선 수 (예: 12구간 × 18노선 = 216차원) / 역 단위로 세분 | B, 배치 구현 전 |
| ES 증분 색인 방식 | Logstash JDBC 입력 / Airflow 마지막 작업에서 bulk upsert | A |
| 공개 접속 주소 | ✅ 결정: EC2 nginx 직접 공개 + DuckDNS 고정 주소 `yeoyu-subway.duckdns.org` + Let's Encrypt HTTPS (12/22) | A, D-3 |

---

## 7. 부록: 화면 와이어프레임

영역마다 `[출처]`를 표시했다. 출처: **원본**(노선도·시간표), **실시간**(Redis), **추천**(추천 엔진), **집계**(Spark 결과), **유사**(pgvector), **검색**(ES), **AI**.

### 7.1 메인 · 결과 (✅ 구현, Vue 이전 🔄)

```text
┌───────────────────────────────────────────────────────────────────────────┐
│ ↗ 여유 YEOYU          출발 시각 찾기 | 노선도 | 리포트   ● 실제 시간표 × 실시간  07:55 │
├──────────────────────────────┬────────────────────────────────────────────┤
│ 01 언제, 어디로 가시나요?        │ 02 지금, 어떤 열차를 탈까요?   [추천] 기준 07:55:12 │
│ ┌────────────────────────┐   │ ● 실시간 반영 14개 열차  [실시간] collected_at 07:55 │
│ │ 출발역  왕십리        ⇅ │   │ ┌────────────────────────────────────────┐ │
│ │ 도착역  강남            │   │ │ [권장] [가장 늦은] [빠른 도착] [환승 적은]     │ │
│ └────────────────────────┘   │ ├────────────────────────────────────────┤ │
│  [검색] 역 자동완성             │ │ 08:21 승차  →  08:51 도착   여유 9분          │ │
│ 도착 목표  2026-12-18 09:00    │ │ ② 2241 · 일반 · 성수 방면                     │ │
│ [1시간 뒤][1시간 반][2시간 뒤]    │ │   예정 08:20 → +90초 ⚡실시간 반영  [실시간]    │ │
│ 환승 경로 비교          (●)     │ │   강남 도착 08:51 (예정 08:49:30)             │ │
│ 도착 여유 [5분▾] 최대 환승 [3▾]  │ │ ▸ 구간 펼치기: 정차역 · 근거  [추천][집계][유사] │ │
│ ▸ 환승·혼잡 대기 조건            │ └────────────────────────────────────────┘ │
│ [ 실제 열차로 경로 찾기 ↗ ]       │ 대안 2·3 …                          [추천]   │
│                              │ ⚠ 경고 목록 (실시간 실패·시간표 미확보)  [추천]  │
├──────────────────────────────┴────────────────────────────────────────────┤
│ 노선도  [출발역 선택|도착역 선택]  노선 필터 ①②③…   [원본]                      │
│   ━━━━━● 왕십리 ━━━━━━━━━━━━━━━━━━━━● 강남   (선택 경로만 진하게)  [추천]         │
│        ▸ 열차 점: 최근 90초 관측, 오래되면 흐리게              [실시간]             │
├───────────────────────────────────────────────────────────────────────────┤
│ ▸ 최근 수집 내역 보기: 노선별 최근 수집 시각, 마지막 배치 결과          [원본]          │
└───────────────────────────────────────────────────────────────────────────┘

결과 없음 (status=unreachable)            오류 (400)
┌──────────────────────────────────┐    ┌──────────────────────────────────┐
│ 목표 시각까지 도착할 수 있는        │    │ ⚠ 목표 도착 시각은 현재 이후        │
│ 열차가 없어요.                    │    │   7일 이내로 설정해 주세요.         │
│ 가장 빠르면 09:27 도착 [추천]      │    │   (입력칸 아래, 해당 칸 강조)        │
│ [목표 시각 30분 늦추기]            │    └──────────────────────────────────┘
└──────────────────────────────────┘
```

### 7.2 지연 리포트 (🔶 계획)

```text
┌───────────────────────────────────────────────────────────────────┐
│ 지연 리포트   [ 2호선 강남 퇴근 🔍 ]  [검색] → "2호선 <em>강남</em> 하행 18시"  │
│              [노선 2호선▾] [역 강남] [하행▾] 기간 (●7일 ○30일) [PDF ⬇]     │
├───────────────────────────────────────────────────────────────────┤
│ 시간대별 평균 지연 (초)                        기준 12-17 21:06 [집계]  │
│  06시 ▇▇ 35     07시 ▇▇▇▇ 62     08시 ▇▇▇▇▇ 74     09시 ▇▇ 41     │
│  17시 ▇▇▇ 55    18시 ▇▇▇▇▇▇ 101   19시 ▇▇▇▇ 70     20시 ▇▇ 38     │
│  P90 막대 겹침 · 칸마다 표본 수 표시                       [집계]      │
├───────────────────────────────────────────────────────────────────┤
│ 일별 추이 (08시)   12-01 ─ 12-02 ─ … ─ 12-17 (주말 빈칸)  [집계·HDFS]  │
│ 오늘과 비슷했던 날: 12-03, 11-26, 12-10 …                  [유사]      │
└───────────────────────────────────────────────────────────────────┘
결과 없음: "이 조건은 표본이 2건 미만이에요"  ·  오류(503): "통계를 불러오지 못했어요"
```

### 7.3 AI 비서 (🔶 계획)

```text
┌───────────────────────────────────────────────────────────────────┐
│ AI 출근 비서                                                        │
│ 나: 내일 9시까지 역삼역 가려면 대곡에서 몇 시 열차 타야 해?               │
│ 비서: 대곡 → 역삼, 내일 09:00 도착으로 찾았어요.  [AI]                  │
│  ┌─────────────────────────────────────────────┐                  │
│  │ 08:02 승차 → 08:51 도착 · 여유 9분 · 환승 2회 [추천] │                  │
│  └─────────────────────────────────────────────┘                  │
│  이 열차를 고른 이유: … 2호선 역삼 평일 8시 평균 74초 지연을 반영 [AI]       │
│  근거 ▸ 계산 기준 문서 [유사] ▸ 지연 통계(12-17) [집계]                 │
│ [ 질문 입력 ……………………………………………… ] [보내기]                           │
└───────────────────────────────────────────────────────────────────┘
역을 못 찾음: "어느 역에서 출발하시나요?" · 오류(503): "AI 응답이 지연돼요. 직접 검색을 이용해 주세요"
```

---

## 8. 저장소 구조와 실행

### 8.1 지금 구조와 옮길 곳

| 지금 위치 | 하는 일 | 전환 후 위치 | 비고 |
|---|---|---|---|
| `collector.py`, `src/subway_collect/` | 수집기, 시간표 적재, 도착·지연 규칙(`derive.py`) | 그대로 | `derive.py`는 Flink 작업이 import |
| `kafka_pipeline.py` (DB → Kafka 릴레이) | 위치 전송 | 삭제 🔄 | 수집기가 직접 전송 |
| `stream_pipeline.py`, `stream_state.py`, 지연 처리 프로세스 | 도착·지연·Redis | `pipelines/streaming/flink/` 🔄 | PyFlink 작업 |
| — | 일 배치 | `pipelines/batch/spark/`, `pipelines/batch/dags/` 🔶 | Spark 작업, Airflow DAG |
| `services/web/*.py` | 추천 엔진, 경로 탐색, 구형 표준 라이브러리 서버 | `services/backend/` (Django) | 추천 로직 모듈은 재사용, `services/web/server.py`는 Django 운영 확인 후 삭제(12/19, git 기록에 남음) |
| `services/web/public/` | 기존 HTML/CSS/JS 화면·동작 | `services/frontend/src/components/` (Vue 3 + Vite) | 화면·상호작용은 Vue. Python 계산 모듈은 Django에서 호출 |
| — | RAG·Agent, 벡터 | `services/api/assistant/` 🔶 | |
| `infra/kafka.compose.yml`, `*.service` | Kafka·Redis, systemd | `infra/docker-compose.yml` 🔄 | EC2 한 대의 전체 스택 (수집기는 systemd 유지) |
| `sql/postgres/schema.sql` | 서비스 원본 스키마 | 그대로 + pgvector 표 🔶 | 옛 SQLite 스키마는 12/19 삭제 (git 기록에 남음) |
| `data/archive/` | 로컬 Parquet 보관 | HDFS `/subway/` 🔄 | |

### 8.2 지금 실행하는 방법

```bash
# 수집기 (EC2, systemd). DATABASE_URL과 API 키는 .env에
python collector.py --doctor      # 설정·키 유무 확인, 네트워크 요청 없음
python collector.py               # 평일 출퇴근 시간 수집
python collector.py --status      # 저장 건수·매칭 상태

# 웹 개발: 터미널 1 (Django API)
python -m pip install -r services/backend/requirements.txt
python services/backend/manage.py runserver 127.0.0.1:8000

# 웹 개발: 터미널 2 (Vue 화면)
cd services/frontend
npm ci
npm run dev                       # http://127.0.0.1:5173

# 테스트
python -m unittest discover -s tests -v
```

필요한 환경 변수는 [.env.example](.env.example), 수집기 옵션·시간표 적재·호출량 설정은 [docs/collector-guide.md](docs/collector-guide.md), 실시간 경로는 [docs/stream-serving.md](docs/stream-serving.md)를 본다. 전체 스택(`docker compose up`) 실행 방법은 6.2의 0번 작업 후 이 절에 추가한다.
