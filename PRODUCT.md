# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Commuters on Seoul metropolitan subway lines, on weekdays. Two equal scenes, confirmed 2026-12-22:
- on a phone, one hand, on the way to the station, checking "when do I have to leave to arrive by 08:40?"
- on a PC (including the 2026-12-24 SSAFY capstone presentation on a large screen), comparing routes and reading the map.

## Product Purpose

"여유" recommends when to leave and which trains to take so the rider arrives by a target time (or as early as possible), using official timetables corrected by delays measured from live train positions. Success: the rider trusts one departure time and the exact trains, and sees early when a delay breaks a transfer.

## Positioning

Unlike map apps that show a typical route duration, 여유 plans on actual train runs (RAPTOR over the official timetable, 19 lines, 566 stations) and corrects them with delays measured from its own 15-second train-position collection (weekdays 06:30–09:30, 17:30–20:30), including following the chosen trains live.

## Operating Context

- Phone in motion, glance reading, outdoors or on a platform; PC at a desk or projected in a presentation room.
- Weekday timetables only; weekend and holiday searches are refused on purpose.
- Live data exists only during collection hours; outside them results say they are timetable-based.

## Capabilities and Constraints

- Search by origin, destination, arrive-by or depart-at time (now to 7 days), max transfers, transfer margin, trains to let pass.
- Four result tabs: 가장 늦게 출발, 가장 빨리 도착, 추천 (5분 여유), 환승 적게; up to three alternatives; previous/next train; live trip following with transfer choices and detours.
- Seoul subway network map (official layout), station menu, station timetable dialog, collector status panel, method dialog.
- Favorites saved in this browser only (max 5).
- Stack: Django backend, Vue 3 frontend (Vite). The web UI is co-edited with a teammate; live data formats stay unchanged.

## Brand Commitments

- Name 여유 and its supplied logo (train-clock symbol `services/frontend/public/brand/icon.png`, wordmark `wordmark.png`, dark teal) stay as they are.
- Copy is plain Korean; times in 24-hour HH:MM.

## Evidence on Hand

Real timetables, real delay statistics, and real live positions on the server. No user testimonials or usage numbers; do not invent them.

## Product Principles

- The departure time and the trains are the answer; everything else supports them.
- Say what the number is based on (timetable, live, or 30-day average).
- Never hide uncertainty: delays, missed transfers, missing data are stated plainly.
- Readable at a glance on a phone: no small or faint text.

## Accessibility & Inclusion

Text contrast at least 4.5:1, phone-size tap targets, keyboard-reachable controls, reduced motion respected. The user explicitly rejects small or faint text, an empty-looking screen, excess color, and heavy motion or effects.
