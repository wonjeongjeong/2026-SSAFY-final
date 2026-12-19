"""GTX-A 열차시간표 XLSX를 고정 시간표(static_timetable)로 적재한다.

출처: GTX-A 공식 사이트 이용안내 > 열차시간표 (https://gtx-a.com/trainT.do) 를 역·방향별로 옮긴 XLSX.
  시트 '시간표' 열: 노선구간, 역순서, 역코드, 역이름, 방향(상행/하행), 종착역, 출발시각, 시, 분, 운행일기준분, 첫차, 막차
  (운행일기준분은 자정을 넘으면 1440 이상: 00:38 → 1478)

열차번호가 없다
  역마다 출발 시각만 있고 몇 번째 열차인지 이어 주는 칸이 없다. GTX-A는 구간 안에서 추월하지 않으므로
  같은 구간·방향에서 "출발역의 k번째 출발 = 다음 역의 k번째 출발"로 운행을 다시 만든다.
  역마다 편수가 다르거나 시각이 노선 순서대로 늘지 않으면 묶지 않고 멈춘다(ValueError).
  실시간 열차번호도 시간표와 이어지지 않으므로 출발역 기준 짝짓기(derive.ORIGIN_PAIRING_LINES)로 짝짓는다.

한계
  - 출발 시각만 있다: 중간역은 '도착 관측 − 출발 시각'이라 정차 시간만큼 지연이 작게 잡힌다(분 단위 시각).
  - 종착역(서울역·운정중앙·수서·동탄 방향 끝)은 시각이 없어 지연을 계산하지 않는다.
  - 요일 구분이 없다. 수집이 평일만이라 평일로 적재한다.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
from pathlib import Path

from .config import now
from .korail import read_sheets
from .standard_timetable import WILDCARD, clock
from .storage import dumps, identity

LINE = 'GTX-A'
SOURCE_URL = 'https://gtx-a.com/trainT.do'
DIRECTION_CODES = {'상행': '0', '하행': '1'}   # 위치 API updnLine과 같은 코드 (12/17 실데이터: 0 = 운정중앙·수서 방면)
SEGMENTS = {'운정중앙-서울역': 'U', '수서-동탄': 'S'}   # 편 번호의 구간 글자
HEADER = ('노선구간', '역순서', '역코드', '역이름', '방향', '종착역', '출발시각', '시', '분', '운행일기준분')


def read_rows(path):
    sheets = dict(read_sheets(path))   # 기존 XLSX 읽기(추가 패키지 없음). 숫자는 float, 글자는 str
    if '시간표' not in sheets:
        raise ValueError(f'No sheet 시간표 in {path}')
    rows = [[cells.get(column) for column in range(1, len(HEADER) + 1)] for _, cells in sheets['시간표']]
    if tuple(rows[0]) != HEADER:
        raise ValueError(f'Unexpected GTX-A timetable header: {rows[0]}')
    out = []
    for row in rows[1:]:
        if row[0] is None:
            continue
        segment, order, code, station, direction, terminal, _, _, _, minutes = row
        if direction not in DIRECTION_CODES:
            raise ValueError(f'Unknown direction {direction!r}')
        out.append(dict(segment=segment, order=int(order), code=code, station=station, direction=direction,
                        terminal=terminal, minutes=int(minutes)))
    return out


def build_trips(rows):
    """→ [dict(segment, direction, number, origin, terminal, stops=[(역, 운행일기준분)])] 구간·방향마다 k번째 출발끼리 묶는다."""
    groups = defaultdict(lambda: defaultdict(list))
    terminals = defaultdict(set)
    for row in rows:
        groups[(row['segment'], row['direction'])][(row['order'], row['station'])].append(row['minutes'])
        terminals[(row['segment'], row['direction'])].add(row['terminal'])
    trips = []
    for (segment, direction), stations in sorted(groups.items()):
        if len(terminals[(segment, direction)]) != 1:
            raise ValueError(f'{segment} {direction}: 종착역이 여러 개 {terminals[(segment, direction)]}')
        terminal = terminals[(segment, direction)].pop()
        # 하행은 역순서가 커지는 쪽, 상행은 작아지는 쪽으로 달린다
        route = sorted(stations, reverse=(direction == '상행'))
        counts = {name: len(stations[(order, name)]) for order, name in route}
        if len(set(counts.values())) != 1:
            raise ValueError(f'{segment} {direction}: 역마다 편수가 다르다 {counts}')
        times = [sorted(stations[key]) for key in route]
        for k in range(len(times[0])):
            stops = [(name, times[i][k]) for i, (_, name) in enumerate(route)]
            if any(b[1] <= a[1] for a, b in zip(stops, stops[1:])):
                raise ValueError(f'{segment} {direction} {k + 1}번째: 시각이 노선 순서대로 늘지 않는다 {stops}')
            trips.append(dict(segment=segment, direction=direction, number=k + 1, origin=route[0][1],
                              terminal=terminal, stops=stops))
    return trips


def load_gtx_timetable(store, path, valid_from='2026-11-01', day_type='평일'):
    """XLSX 하나를 적재한다. 같은 파일을 다시 넣으면 건너뛴다. 같은 시행일에 다른 파일이 있으면 멈춘다."""
    path = Path(path)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    other = store.db.execute('SELECT DISTINCT source_sha256 FROM static_timetable WHERE line=? AND valid_from=? '
                             'AND day_type=? AND source_sha256<>?', (LINE, valid_from, day_type, sha)).fetchall()
    if other:
        raise ValueError(f'{LINE} {valid_from} {day_type}에 다른 파일이 이미 있다. 새 시간표는 --valid-from을 새 날짜로')
    trips = build_trips(read_rows(path))
    loaded_at = now().isoformat()
    inserted = 0
    with store.db:
        for trip in trips:
            # 편 번호: GTXA-구간(U·S) + 방향(1 하행·0 상행, 위치 API와 같은 코드) + 순번. 예: GTXA-U1-005
            # 실시간 열차번호와는 비교하지 않는다 (출발역 기준 짝짓기)
            if trip['segment'] not in SEGMENTS:
                raise ValueError(f"Unknown segment {trip['segment']!r}")
            train = f"GTXA-{SEGMENTS[trip['segment']]}{DIRECTION_CODES[trip['direction']]}-{trip['number']:03d}"
            for order, (station, minutes) in enumerate(trip['stops']):
                at = clock(minutes * 60)
                payload = dict(source=path.name, sourceUrl=SOURCE_URL, sha256=sha, trainNoRaw=train, dayLabel=day_type,
                               runType='일반', dptreStnNm=trip['origin'], arvlStnNm=trip['terminal'], stnNm=station,
                               order=order, segment=trip['segment'], updnLine=DIRECTION_CODES[trip['direction']],
                               timeKind='departure')
                inserted += store.insert('static_timetable', dict(
                    event_id=identity(['gtx', sha, day_type, train, station]), source=path.name, source_sha256=sha,
                    valid_from=valid_from, day_type=day_type, line=LINE, train_no=train, station_name=station,
                    direction=WILDCARD, arrival_time=at, departure_time=at, payload_json=dumps(payload),
                    loaded_at=loaded_at))
    summary = defaultdict(int)
    for trip in trips:
        summary[f"{trip['segment']} {trip['direction']}"] += 1
    return dict(file=path.name, sha256=sha, line=LINE, valid_from=valid_from, day_type=day_type,
                trips=dict(summary), stops=sum(len(t['stops']) for t in trips), inserted=inserted)
