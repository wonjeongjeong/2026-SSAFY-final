# 여유 Vue 프론트엔드

```powershell
npm install
npm run dev
```

Vue/Vite 개발 서버는 `127.0.0.1:5173`, Django API는 `127.0.0.1:8000`에서 실행합니다.
`/api` 요청은 Vite가 Django로 전달합니다.

화면은 `SiteHeader`, `IntroBanner`, `PlannerSidebar`, `JourneyResults`, `NetworkMap`, `CollectorPanel`, `SiteFooter`, `MethodDialog` Vue 컴포넌트로 나눴습니다. 입력·자동완성·추천 요청과 갱신·이동 중 안내·지도 선택/확대/이동·수집 상태 표시를 Vue 상태와 이벤트가 처리합니다. 시간표 계산과 경로 탐색 알고리즘은 Django API에서 실행합니다.
