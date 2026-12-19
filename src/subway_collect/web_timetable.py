"""웹 경로 추천용 평일 시간표 묶음.

1~8호선은 API로 받은 최근 평일 시간표(timetable)를, 나머지 노선은 노선별 최신 표준 시간표
(static_timetable, 평일)를 웹 형식으로 바꿔 한 파일에 담는다.

표준 시간표에는 방향이 없어서(direction='*') 실제 수집과 짝지은 기록으로 정한다.
  1. 짝지은 도착이 있는 열차: 그 도착들의 방향(0 상행, 1 하행) 중 많은 쪽
  2. 없는 열차: 1번 열차들이 지나간 '역 A → 다음 역 B' 구간의 방향 투표
GTX-A처럼 출발 시각만 있는 시간표는 종착역 시각이 없다. 반대 방향 열차의
'종착역 → 다음 역' 시간 중앙값으로 종착역 도착 시각을 채운다 (내리기만 가능).
"""
from collections import Counter, defaultdict
from statistics import median

COLUMNS = ['line', 'number', 'station', 'direction', 'arrival', 'departure', 'day_type', 'branch',
           'origin', 'destination', 'express', 'valid_from', 'valid_until', 'temporary']
SOURCE = {
    'api': 'https://www.data.go.kr/data/15143847/openapi.do',
    'static': 'standard timetable xlsx (static_timetable)',
}
DAY_TYPE = '평일'
EXPRESS = {'급행': '급행', '직통': '급행', '특급': '특급'}


def seconds(text):
    if not text:
        return None
    h, m, s = (int(x) for x in str(text).split(':'))
    return h * 3600 + m * 60 + s


def clock(value):
    return f'{value // 3600:02d}:{value % 3600 // 60:02d}:{value % 60:02d}'


def service_seconds(text):
    """자정 넘은 시각을 운행일 기준으로 (00:19 → 24:19). 04시 전에 시작하는 운행은 없다."""
    value = seconds(text)
    return None if value is None else value + 86400 if value < 4 * 3600 else value


def group_static(rows):
    """static 행 → 열차별 정차 목록 (시각 순)."""
    runs = defaultdict(list)
    for r in rows:
        arrival, departure = service_seconds(r['arrival_time']), service_seconds(r['departure_time'])
        if arrival is None and departure is None:
            continue
        runs[(r['line'], r['train_no'])].append({
            'station': r['station_name'], 'arrival': arrival, 'departure': departure,
            'origin': r['origin'], 'destination': r['destination'], 'run_type': r['run_type'],
            'time_kind': r['time_kind'], 'valid_from': str(r['valid_from'])})
    for stops in runs.values():
        stops.sort(key=lambda s: s['departure'] if s['departure'] is not None else s['arrival'])
    return runs


def fill_terminals(runs):
    """출발 시각만 있는 시간표: 종착역 도착 = 마지막 역 출발 + 반대 방향 '종착역→그 역' 시간."""
    travel = defaultdict(list)
    for (line, _), stops in runs.items():
        if len(stops) > 1 and stops[0]['time_kind'] == 'departure':
            travel[(line, stops[0]['station'], stops[1]['station'])].append(
                stops[1]['departure'] - stops[0]['departure'])
    filled = 0
    for (line, _), stops in runs.items():
        last = stops[-1]
        terminal = last['destination']
        if last['time_kind'] != 'departure' or not terminal or terminal == last['station']:
            continue
        samples = travel.get((line, terminal, last['station']))
        if not samples:
            continue
        stops.append({**last, 'station': terminal, 'arrival': last['departure'] + round(median(samples)),
                      'departure': None})
        filled += 1
    return filled


def assign_directions(runs, observed):
    """observed: {(line, train_no): Counter({'0': n, '1': m})} → {(line, train_no): '0'|'1'|None}."""
    known = {}
    for key, votes in observed.items():
        if key in runs and votes:
            direction, count = votes.most_common(1)[0]
            if count * 3 >= sum(votes.values()) * 2:     # 2/3 넘게 한쪽일 때만 믿는다
                known[key] = direction
    segments = defaultdict(Counter)
    for key, direction in known.items():
        stops = runs[key]
        for a, b in zip(stops, stops[1:]):
            segments[(key[0], a['station'], b['station'])][direction] += 1
    result = {}
    for key, stops in runs.items():
        if key in known:
            result[key] = known[key]
            continue
        votes = Counter()
        for a, b in zip(stops, stops[1:]):
            votes.update(segments.get((key[0], a['station'], b['station']), {}))
        result[key] = votes.most_common(1)[0][0] if votes else None
    return result


def static_rows(runs, directions):
    rows, skipped = [], 0
    for key, stops in runs.items():
        direction = directions.get(key)
        if direction is None:
            skipped += 1
            continue
        line, number = key
        for s in stops:
            rows.append([line, number, s['station'], direction,
                         clock(s['arrival']) if s['arrival'] is not None else None,
                         clock(s['departure']) if s['departure'] is not None else None,
                         DAY_TYPE, None, s['origin'], s['destination'],
                         EXPRESS.get(s['run_type'], 'N'), s['valid_from'], None, 'N'])
    return rows, skipped


def export(db, today=None):
    """DB에서 읽기만 한다. 웹 시간표 문서(dict)를 돌려준다."""
    params = (today,) if today else ()
    date = db.execute('SELECT max(fetched_date) AS d FROM timetable WHERE day_type=?'
                      + (' AND fetched_date<=?' if today else ''), (DAY_TYPE, *params)).fetchone()['d']
    api = db.execute(
        "SELECT line,train_no,station_name,direction,arrival_time,departure_time,day_type,"
        "payload_json->>'brlnNm',payload_json->>'dptreStnNm',payload_json->>'arvlStnNm',"
        "payload_json->>'etrnYn',payload_json->>'vldBgngDt',payload_json->>'vldEndDt',payload_json->>'tmprTmtblYn' "
        "FROM timetable WHERE fetched_date=? AND day_type=?", (date, DAY_TYPE)).fetchall() if date else []
    latest = ("SELECT s.* FROM static_timetable s JOIN (SELECT line, max(valid_from) AS v FROM static_timetable "
              "WHERE day_type=? GROUP BY line) m ON s.line=m.line AND s.valid_from=m.v WHERE s.day_type=?")
    static = db.execute(
        "SELECT line, train_no, station_name, arrival_time, departure_time, valid_from, "
        "payload_json->>'dptreStnNm' AS origin, payload_json->>'arvlStnNm' AS destination, "
        "payload_json->>'runType' AS run_type, payload_json->>'timeKind' AS time_kind "
        f"FROM ({latest}) x WHERE line NOT IN (SELECT DISTINCT line FROM timetable WHERE fetched_date=?)",
        (DAY_TYPE, DAY_TYPE, date)).fetchall()
    observed = defaultdict(Counter)
    for r in db.execute(
            "SELECT s.line, s.train_no, a.direction, count(*) AS n FROM delays d "
            "JOIN arrivals a ON a.event_id=d.arrival_id "
            f"JOIN ({latest}) s ON s.event_id=d.timetable_event_id "
            "WHERE d.match_status='matched_observation_interval' AND a.direction IN ('0','1') "
            "GROUP BY 1,2,3", (DAY_TYPE, DAY_TYPE)).fetchall():
        observed[(r['line'], r['train_no'])][r['direction']] += r['n']
    runs = group_static(static)
    filled = fill_terminals(runs)
    directions = assign_directions(runs, observed)
    rows, skipped = static_rows(runs, directions)
    by_line = Counter(r[0] for r in rows)
    return {'service_date': str(date), 'source': SOURCE['api'], 'columns': COLUMNS,
            'rows': [list(r) for r in api] + rows,
            'quality': {'api_rows': len(api), 'static_rows': len(rows), 'static_runs': len(runs) - skipped,
                        'static_runs_without_direction': skipped, 'terminal_arrivals_filled': filled,
                        'observed_runs': sum(1 for k in runs if k in observed),
                        'static_rows_by_line': dict(by_line)}}
