---
version: 1
slug: "services-frontend"
primary_target: "services/frontend"
related_targets: []
---

# Surface brief: services/frontend (route search app)

Scope: visual-only replacement of the whole Vue app (search panel, results, itinerary, map chrome, station timetable, collector panel, dialogs, header/footer). Layout, behavior, and copy stay (confirmed 2026-12-22: "겉모습만 전면 교체"). Logo and name stay.
Mode: Operate. Audience and job: see PRODUCT.md. Phone and PC weigh equally.
Rejections from the user: small or faint text, an empty-looking screen, too many colors, heavy motion or effects.

## Direction contract

THESIS: The app reads like Seoul metro wayfinding signage: hard-edged white panels on concrete grey, sign-black header bands, line colors used only as line identity, and big tabular times. It refuses the category default of soft rounded cards with tinted shadows, pastel accents, pills, and eyebrow labels.

OWN-WORLD: Concrete ground #e8ebed, white panels with 1px #cfd5d9 rules and 4px corners, no card shadows. Sign black #1b1f23 bands carry panel titles in white. Exit-sign yellow #ffd200 with black text is the single action color (primary button, selected tab, focus ring core). Line identity: official line colors as circular roundels with the line number. Pretendard Variable, tabular numerals, times set large.

STORY: The rider picks stations and a time, presses the yellow search button, reads one departure time big, compares alternatives as timetable rows, and follows the itinerary drawn as a line strip.

FIRST VIEWPORT: PC: header band; left search panel with black title band and yellow search button visible; results column with tabs and the selected route's big departure/arrival times; map fills the rest. Phone: header, search panel, yellow button within the first two screens.

FORM: seed: none (pinned) — user chose "역 안내판 (추천)": "서울 지하철 안내 표지에서 가져온 언어: 흰 바탕·먹색 글씨, 호선 색만 강하게, 모서리 거의 없는 판, 큰 시각 숫자를 표처럼 정렬". Signature move: the itinerary drawn as the in-car line strip, a thick line-color rail with ringed stop markers at board/alight and a double-ring transfer marker.

FINISH: "unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"

## Open decisions
- Map SVG drawing stays as is (official layout); only its frame and controls change.
