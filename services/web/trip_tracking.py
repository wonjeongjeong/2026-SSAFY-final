"""Refresh the active train and find a feasible continuation."""
from datetime import datetime, timedelta

from journey_search import leg
from raptor import selected_search
from planner import KST, integer
from prediction import apply_live
from timetable_data import LINES, STATIONS, base_runs
from transfers import TransferPolicy
from live_data import live_snapshot, history_days_between

Search = selected_search()  # RAPTOR; SEARCH_ENGINE=legacy for the previous search


def update_trip(payload, now=None):
    now = now or datetime.now(KST)
    trip_id = payload.get('trip_id')
    service_date = payload.get('service_date')
    destination = payload.get('destination')
    if not isinstance(trip_id, str) or len(trip_id) != 18:
        raise ValueError('현재 열차 정보를 확인할 수 없습니다. 경로를 다시 선택해 주세요.')
    if not isinstance(service_date, str):
        raise ValueError('운행 날짜 정보가 없습니다. 경로를 다시 선택해 주세요.')
    try:
        date = datetime.fromisoformat(service_date).date()
    except ValueError:
        raise ValueError('운행 날짜를 확인해 주세요.') from None
    if destination not in STATIONS:
        raise ValueError('도착역을 다시 선택해 주세요.')
    start_index = integer(payload.get('start_index'), 0, 500, '현재 구간 시작')
    end_index = integer(payload.get('end_index'), 1, 500, '현재 구간 도착')
    extra = integer(payload.get('transfer_extra_minutes', 1), 0, 20, '환승 추가 여유')
    boarding = integer(payload.get('boarding_seconds', 30), 0, 120, '승차 여유(초)')
    maximum = integer(payload.get('max_transfers', 3), 0, 4, '최대 환승 횟수')
    raw_overrides = payload.get('transfer_overrides', {})
    if not isinstance(raw_overrides, dict) or len(raw_overrides) > 100:
        raise ValueError('환승시간 입력을 확인해 주세요.')
    overrides = {}
    for key, value in raw_overrides.items():
        parts = key.split(':')
        if (len(parts) not in (3, 5) or parts[0] not in STATIONS
                or parts[1] not in LINES or parts[2] not in LINES):
            raise ValueError('환승역과 노선을 확인해 주세요.')
        overrides[key] = integer(value, 0, 3600, '환승 이동시간(초)')

    runs, _ = base_runs(date.isoformat())
    run = next((value for value in runs if value['id'] == trip_id), None)
    if run is None:
        raise ValueError('현재 열차의 시간표를 찾지 못했습니다. 경로를 다시 계산해 주세요.')
    if start_index >= len(run['stops']) or end_index >= len(run['stops']) or end_index <= start_index:
        raise ValueError('현재 열차 구간 정보가 올바르지 않습니다.')

    feed = live_snapshot(history_days=history_days_between(now,now+timedelta(hours=4)))
    relevant = [value for value in runs if value['stops'][-1]['arrival'] >= now.timestamp()]
    predicted, stats = apply_live(relevant, feed, now)
    active = next((value for value in predicted if value['id'] == trip_id), None)
    if active is None:
        raise ValueError('현재 열차 운행 정보를 찾지 못했습니다.')
    start = active['stops'][start_index]
    end = active['stops'][end_index]
    if end['station'] not in STATIONS:
        raise ValueError('현재 구간의 도착역을 확인할 수 없습니다.')

    policy = TransferPolicy(extra * 60, overrides, boarding)
    active_search = Search(predicted, policy, now.timestamp(), now.timestamp() + 4 * 3600, 0)
    current_leg = active_search.summarize([leg(active, start_index, end_index)])['legs'][0]
    arrival_at_station = end['arrival']
    continuation = None
    if end['station'] != destination:
        continuation_start = max(arrival_at_station, now.timestamp())
        continuation_search = Search(predicted, policy, continuation_start,
                                     continuation_start + 4 * 3600, maximum)
        candidates = continuation_search.search(
            end['station'], destination,
            initial_line=active['line'], initial_direction=active['direction'])
        continuation = candidates[0] if candidates else None

    final_arrival = (continuation['arrive_at'] if continuation else
                     current_leg['arrive_at'] if end['station'] == destination else None)
    if current_leg['basis'] in {'live_projection', 'live_eta', 'live_position'}:
        confidence = '현재 열차 실시간 지연 반영'
    elif current_leg['basis'] in {'historical_average','historical_projection','follow_previous'}:
        confidence = '과거 지연 평균 + 시간표 기준'
    else:
        confidence = '시간표 기준'
    if continuation and continuation['live_legs']:
        confidence += ' · 환승 후 열차 실시간 보정'
    return {
        'as_of': now.isoformat(),
        'current_leg': current_leg,
        'continuation': continuation,
        'destination': destination,
        'arrival_at': final_arrival,
        'confidence': confidence,
        'live': {'available': bool(feed.get('available')),
                 'collected_at': feed.get('collected_at'), **stats},
        'status': 'complete' if end['station'] == destination else
                  'continuation_found' if continuation else 'continuation_missing',
    }
