# 서비스 구현 위치

웹은 Django API([`backend/`](backend/README.md)) + Vue 화면([`frontend/`](frontend/README.md))이고, 추천 계산 모듈은 [`web/`](web/README.md)에 있습니다. 로컬 실행은 프로젝트 루트에서 `start_web.cmd`(Django 8000 + Vite 개발 서버)입니다.

19개 노선 지도·역 검색과 실제 시간표 기반 여러 경로 비교를 제공합니다. EC2를 통해 최신 도착정보와 GTX-A 위치 상태를 조회하고 안전하게 식별한 열차의 후속 시각을 보정합니다. 역별 환승시간과 추가 여유, 앞의 0·1·2대를 보내는 시나리오를 적용해 빠른 도착과 늦은 출발을 탐색합니다. [현재 방식과 미확보 데이터](web/README.md)를 확인하세요.

추천은 Django API(`/api/recommendations`, `/api/route/shift` 등)가 `web/`의 RAPTOR 경로 탐색(`raptor.py`)으로 계산합니다. 옛 방식 `journey_search.py`는 되돌리기용으로 남겨 두었습니다(`SEARCH_ENGINE=legacy`). 실시간 열차 위치·지연은 서버의 stream-api(`/snapshot`, Redis)에서 받아 보정하고, 연결이 안 되면 시간표 기준으로 계산합니다. 노선도는 서울시 공식 노선도 배치를 옮긴 `web/metro_map.json`으로 그리며, 지도나 역 검색으로 출발·도착을 고릅니다. 실시간 보정·시간표 기준·환승 가정은 결과 화면에서 구분해 보여 줍니다.
