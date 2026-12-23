"""역 시간표: 한 역에서 앞으로 탈 수 있는 열차를 노선·방향별로. 시각·순서는 원래 시간표, 실시간 지연은 옆에 따로 (예상 시각).

방향 이름은 상행/하행 대신 '다음 역 방면'으로 쓴다 (노선마다 0/1의 뜻이 달라 틀릴 수 있어서). 행선지는 열차마다 표시.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime, timedelta
from functools import lru_cache

from timetable_data import KST, STATIONS, LINES, base_runs
from prediction import apply_live
from live_data import live_snapshot

WINDOW_MINUTES = 60   # 지금부터 이 시간 안에 떠나는 열차
PER_GROUP = 4         # 노선·방향마다 보여 줄 열차 수
LINE_ORDER = {line: i for i, line in enumerate(LINES)}
BASIS_LABEL = {'live_eta': '실시간', 'live_position': '실시간', 'live_projection': '실시간',
               'historical_average': '평소 지연 반영', 'historical_projection': '앞 구간 지연 반영', 'timetable': '시간표',
               'follow_previous': '앞 열차 지연 반영'}
# 같은 선로의 뒤 열차는 앞 열차보다 적어도 이만큼(시간표 간격이 더 짧으면 그만큼) 뒤에 온다 (prediction.keep_order와 같은 값).
# 12/23 08:56 예측을 실제 도착과 비교: 간격 2분이면 고친 정차의 차이 중앙값 96→114초로 나빠지고, 0초(앞 열차보다 먼저만 안 오게)면 109→82초로 좋아짐
FOLLOW_SECONDS = 0


def keep_order(trains):
    """같은 선로에서 뒤 열차가 앞 열차를 앞지르지 않게 (12/22: 17:27 열차 실시간 +14분 = 17:41, 17:32 열차 평소 지연 +7분 = 17:39로 뒤집힘).

    trains는 한 역·노선·방향(다음 역)의 시간표 순서 목록. 실시간 정보가 없는 열차(평소 지연·시간표 추정)만 미루고,
    실시간으로 확인한 열차는 그대로 둔다. 급행은 완행을 앞지를 수 있어 급행·완행을 따로 잇는다.
    """
    last = {}
    for train in trains:
        previous = last.get(train['express'])
        last[train['express']] = train
        if previous is None or str(train.get('basis_code') or '').startswith('live_'):
            continue
        at = datetime.fromisoformat
        gap = min(FOLLOW_SECONDS, max(0, (at(train['scheduled_at']) - at(previous['scheduled_at'])).total_seconds()))
        shift = max((at(previous['arrival_at']) - at(train['arrival_at'])).total_seconds() + gap,
                    (at(previous['departure_at']) - at(train['departure_at'])).total_seconds() + gap)
        if shift <= 0:
            continue
        train['arrival_at'] = (at(train['arrival_at']) + timedelta(seconds=shift)).isoformat()
        train['departure_at'] = (at(train['departure_at']) + timedelta(seconds=shift)).isoformat()
        train['delay_minutes'] = round((at(train['departure_at']) - at(train['scheduled_at'])).total_seconds() / 60)
        train['basis'], train['basis_code'] = BASIS_LABEL['follow_previous'], 'follow_previous'


def build_index(runs):
    """역별 시간표 목록: 역 → 그 역에서 탈 수 있는 (출발 시각, 운행) 목록을 시각 순으로. 시간표를 읽을 때 한 번만 만든다."""
    index = defaultdict(list)
    for run in runs:
        for i, stop in enumerate(run['stops'][:-1]):   # 종착역은 탈 수 없어서 뺀다
            if stop['can_board']: index[stop['station']].append((stop['departure'], id(run), run))
    for rows in index.values(): rows.sort(key=lambda row: row[:2])
    return {station: ([row[0] for row in rows], [row[2] for row in rows]) for station, rows in index.items()}


@lru_cache(maxsize=4)
def day_index(day_text):
    # base_runs와 같은 운행일 단위로 캐시 (base_runs도 캐시라 같은 운행 객체를 가리킨다)
    return build_index(base_runs(day_text)[0])


def service_days(now):
    # 운행일은 새벽 6시 전이면 전날 (자정 넘은 막차), 그 시각의 첫차를 위해 오늘 것도 본다
    return sorted({(now - timedelta(days=1 if now.hour < 6 else 0)).date(), now.date()})


def warm(now=None):
    """웹이 켜질 때 미리 읽기: 지금 쓰는 운행일의 시간표(추천과 같은 캐시)와 역별 목록.
    첫 요청 때 어차피 읽는 것만 읽어서 메모리는 늘지 않는다 (하루치 약 270MB/일꾼, 다음 날까지 읽으면 +70MB)."""
    for day in service_days(now or datetime.now(KST)): day_index(day.isoformat())


def nearby_runs(index, station, low, high):
    """그 역에서 low~high 사이에 떠나는 운행만 (시각 목록에서 이분 탐색)."""
    times, runs = index.get(station, ([], []))
    return runs[bisect_left(times, low):bisect_right(times, high)]


def station_timetable(station, now=None, runs=None, feed=None, minutes=WINDOW_MINUTES):
    if station not in STATIONS: raise ValueError('역을 목록에서 선택해 주세요.')
    now = now or datetime.now(KST)
    start, end = now.timestamp() - 60, (now + timedelta(minutes=minutes)).timestamp()
    # 이 역에서 탈 수 있고(종착이 아님) 시간 안에 떠나는 운행만 실시간 보정 (앞뒤 20분 여유: 지연으로 들어오는 열차)
    low, high = start - 1200, end + 1200
    if runs is None:
        indexes = [day_index(day.isoformat()) for day in service_days(now)]
    else:
        indexes = [build_index(runs)]   # 테스트처럼 운행을 직접 줄 때
    # 한 운행이 이 역을 두 번 지나도(순환선) 한 번만
    nearby = list({id(run): run for index in indexes for run in nearby_runs(index, station, low, high)}.values())
    if feed is None: feed = live_snapshot()
    predicted, stats = apply_live(nearby, feed, now)
    groups = defaultdict(list)
    for run in predicted:
        for i, stop in enumerate(run['stops'][:-1]):
            # 기준은 원래 시간표 시각: 1시간 안에 시간표상 떠나는 열차. 단, 늦어져 아직 안 떠난 열차는 시간표 시각이 지나도 남긴다
            scheduled = stop.get('scheduled_departure', stop['departure'])
            if stop['station'] != station or not stop['can_board'] or stop['departure'] < start or scheduled > end: continue
            # 노선 + 다음 역으로 묶는다: 같은 방향이라도 지선(신도림 → 까치산)은 따로
            key = (run['line'], str(run['direction']), STATIONS[run['stops'][i + 1]['station']]['name'])
            groups[key].append({
                'departure_at': datetime.fromtimestamp(stop['departure'], KST).isoformat(),
                'arrival_at': datetime.fromtimestamp(stop['arrival'], KST).isoformat(),   # 'N분 뒤'는 도착 기준 (카카오맵과 같게)
                'scheduled_at': datetime.fromtimestamp(scheduled, KST).isoformat(),
                'delay_minutes': round((stop['departure'] - scheduled) / 60),
                'basis': BASIS_LABEL.get(stop.get('basis'), '시간표'), 'destination': run['destination'],
                'express': run['express'], 'train_no': run['number'],'live_train_no':run.get('live_number'),'trip_id':run['id'],
                'basis_code':stop.get('basis'),'observed_at':stop.get('observed_at'),
                'live_progress':run.get('live_progress')})
    result = []
    for (line, direction, toward), trains in sorted(groups.items(), key=lambda item: (LINE_ORDER.get(item[0][0], 99), item[0][1], item[0][2])):
        trains.sort(key=lambda t: (t['scheduled_at'], t['departure_at']))   # 시간표 순서
        keep_order(trains)
        result.append({'line_id': line, 'line_name': LINES[line]['name'], 'direction': direction,
                       'toward': toward, 'trains': trains[:PER_GROUP]})
    return {'station': station, 'name': STATIONS[station]['name'], 'as_of': now.isoformat(), 'minutes': minutes,
            'live': {'available': bool(feed.get('available')), 'used_anchors': stats['used_anchors'],
                     'passed_boardings':stats.get('passed_boardings',0)}, 'groups': result}
