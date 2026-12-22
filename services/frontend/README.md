# 여유 Vue 프론트엔드

```powershell
npm install
npm run dev
```

Vue/Vite 개발 서버는 `127.0.0.1:5173`, Django API는 `127.0.0.1:8000`에서 실행합니다.
`/api` 요청은 Vite가 Django로 전달합니다.

화면은 `SiteHeader`, `IntroBanner`, `PlannerSidebar`, `JourneyResults`, `StationTimetable`, `NetworkMap`, `CollectorPanel`, `SiteFooter`, `MethodDialog`, `ToastNotice`, `AssistantPanel`(여유 AI, 말로 묻는 비서) Vue 컴포넌트로 나눴고, 아이콘은 `AppIcon`(직접 그린 SVG)에 모았습니다. 자주 가는 경로는 `favorites.js`가 브라우저(localStorage)에 저장합니다. 스타일은 `services/web/public/`의 CSS 4개 뒤에 `src/styles/`의 brand·readability·signage 순서로 덮어씁니다(`main.js`). 입력·자동완성·추천 요청과 갱신·이동 중 안내·지도 선택/확대/이동·수집 상태 표시를 Vue 상태와 이벤트가 처리합니다. 시간표 계산과 경로 탐색 알고리즘은 Django API에서 실행합니다.
