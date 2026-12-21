"""역 시간표: 한 역에서 앞으로 탈 수 있는 열차를 노선·방향별로 (추천과 같은 시간표 + 실시간 보정).

방향 이름은 상행/하행 대신 '다음 역 방면'으로 쓴다 (노선마다 0/1의 뜻이 달라 틀릴 수 있어서). 행선지는 열차마다 표시.
"""
from collections import defaultdict
from datetime import datetime, timedelta

from timetable_data import KST, STATIONS, LINES, base_runs
from prediction import apply_live
from live_data import live_snapshot

WINDOW_MINUTES = 60   # 지금부터 이 시간 안에 떠나는 열차
PER_GROUP = 4         # 노선·방향마다 보여 줄 열차 수
LINE_ORDER = {line: i for i, line in enumerate(LINES)}
BASIS_LABEL = {'live_eta': '실시간', 'live_position': '실시간', 'live_projection': '실시간',
               'historical_average': '평소 지연 반영', 'timetable': '시간표'}


def station_timetable(station, now=None, runs=None, feed=None, minutes=WINDOW_MINUTES):
    if station not in STATIONS: raise ValueError('역을 목록에서 선택해 주세요.')
    now = now or datetime.now(KST)
    start, end = now.timestamp() - 60, (now + timedelta(minutes=minutes)).timestamp()
    if runs is None:
        # 운행일은 새벽 6시 전이면 전날 (자정 넘은 막차), 그 시각의 첫차를 위해 오늘 것도 본다
        days = {(now - timedelta(days=1 if now.hour < 6 else 0)).date(), now.date()}
        runs = [run for day in sorted(days) for run in base_runs(day.isoformat())[0]]
    # 이 역에서 탈 수 있고(종착이 아님) 시간 안에 떠나는 운행만 실시간 보정 (앞뒤 20분 여유: 지연으로 들어오는 열차)
    nearby = [run for run in runs if any(s['station'] == station and s['can_board'] and i < len(run['stops']) - 1
                                         and start - 1200 <= s['departure'] <= end + 1200 for i, s in enumerate(run['stops']))]
    if feed is None: feed = live_snapshot()
    predicted, stats = apply_live(nearby, feed, now)
    groups = defaultdict(list)
    for run in predicted:
        for i, stop in enumerate(run['stops'][:-1]):
            if stop['station'] != station or not stop['can_board'] or not start <= stop['departure'] <= end: continue
            # 노선 + 다음 역으로 묶는다: 같은 방향이라도 지선(신도림 → 까치산)은 따로
            key = (run['line'], str(run['direction']), STATIONS[run['stops'][i + 1]['station']]['name'])
            groups[key].append({
                'departure_at': datetime.fromtimestamp(stop['departure'], KST).isoformat(),
                'scheduled_at': datetime.fromtimestamp(stop['scheduled_departure'], KST).isoformat(),
                'delay_minutes': round((stop['departure'] - stop['scheduled_departure']) / 60),
                'basis': BASIS_LABEL.get(stop.get('basis'), '시간표'), 'destination': run['destination'],
                'express': run['express'], 'train_no': run['number']})
    result = []
    for (line, direction, toward), trains in sorted(groups.items(), key=lambda item: (LINE_ORDER.get(item[0][0], 99), item[0][1], item[0][2])):
        trains.sort(key=lambda t: t['departure_at'])
        result.append({'line_id': line, 'line_name': LINES[line]['name'], 'direction': direction,
                       'toward': toward, 'trains': trains[:PER_GROUP]})
    return {'station': station, 'name': STATIONS[station]['name'], 'as_of': now.isoformat(), 'minutes': minutes,
            'live': {'available': bool(feed.get('available')), 'used_anchors': stats['used_anchors']}, 'groups': result}
