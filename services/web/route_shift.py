"""고른 경로를 그대로 두고 첫 열차만 한 대 앞(이전차)·뒤(다음차)로 옮긴다.

같은 노선·방향·승하차역을 유지하고, 환승 뒤 구간은 환승 시간을 지켜 탈 수 있는 가장 빠른 열차로 다시 잇는다.
추천 계산은 '지금 탈 수 있는' 열차만 보지만(prediction.close_passed_boardings), 실제로는 그 앞 열차를 탔을 수도 있어서
이전차는 이미 출발한 것으로 보이는 열차도 보여주고 departed로 표시한다.
"""
from datetime import datetime, timedelta
import math

from journey_search import Search, leg
from planner import KST, integer, timestamp
from prediction import apply_live
from timetable_data import LINES, STATIONS, base_runs
from transfers import TransferPolicy
from live_data import live_snapshot, history_days_between

WINDOW = 3 * 3600   # 기준 열차 앞뒤로 이 범위의 열차만 본다
MAX_LEGS = 6


def stop_pair(run, origin, destination, ready=-math.inf):
    """run에서 origin(ready 이후 출발)→destination 구간 (i, j). 없으면 None. 순환 열차는 처음 맞는 구간."""
    stops = run['stops']
    for i, stop in enumerate(stops[:-1]):
        if stop['station'] != origin or stop['departure'] < ready:
            continue
        for j in range(i + 1, len(stops)):
            if stops[j]['station'] == destination:
                return i, j
    return None


def pattern(payload):
    raw = payload.get('legs')
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_LEGS:
        raise ValueError('경로 정보를 확인해 주세요.')
    legs = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError('경로 정보를 확인해 주세요.')
        line, origin, destination = item.get('line_id'), item.get('origin'), item.get('destination')
        direction = str(item.get('direction'))
        if line not in LINES or origin not in STATIONS or destination not in STATIONS or origin == destination:
            raise ValueError('경로 정보를 확인해 주세요.')
        legs.append({'line': line, 'direction': direction, 'origin': origin, 'destination': destination})
    return legs


def shift_route(payload, now=None, runs=None, feed=None):
    now = now or datetime.now(KST)
    legs = pattern(payload)
    step = payload.get('step')
    if step not in ('prev', 'next'):
        raise ValueError('이전차·다음차를 확인해 주세요.')
    trip_id = payload.get('trip_id')
    try:
        reference = timestamp(payload.get('board_at', '')).timestamp()
        date = datetime.fromisoformat(str(payload.get('service_date'))).date()
    except (ValueError, TypeError):
        raise ValueError('기준 열차 정보를 확인해 주세요.') from None
    deadline = None
    if payload.get('deadline'):
        try: deadline = timestamp(payload['deadline']).timestamp()
        except (ValueError, TypeError): raise ValueError('목표 도착 시각을 확인해 주세요.') from None
    extra = integer(payload.get('transfer_extra_minutes', 2), 0, 20, '환승 추가 여유')
    boarding = integer(payload.get('boarding_seconds', 30), 0, 120, '승차 여유(초)')
    raw = payload.get('transfer_overrides', {})
    if not isinstance(raw, dict) or len(raw) > 100:
        raise ValueError('환승시간 입력을 확인해 주세요.')
    overrides = {}
    for key, value in raw.items():
        parts = key.split(':')
        if len(parts) not in (3, 5) or parts[0] not in STATIONS or parts[1] not in LINES or parts[2] not in LINES:
            raise ValueError('환승역과 노선을 확인해 주세요.')
        overrides[key] = integer(value, 0, 3600, '환승 이동시간(초)')

    if runs is None:
        runs, _ = base_runs(date.isoformat())
    relevant = [r for r in runs if r['stops'][-1]['arrival'] >= reference - WINDOW
                and r['stops'][0]['departure'] <= reference + 2 * WINDOW]
    if feed is None:
        start = datetime.fromtimestamp(reference, KST)
        feed = live_snapshot(history_days=history_days_between(start, start + timedelta(hours=4)))
    predicted, _ = apply_live(relevant, feed, now)

    # 첫 구간: 같은 노선·방향으로 출발역→내릴 역을 가는 열차를 출발 순서로 세우고 기준 열차의 앞/뒤를 고른다
    first = legs[0]
    candidates = []
    for run in predicted:
        if run['line'] != first['line'] or run['direction'] != first['direction']:
            continue
        pair = stop_pair(run, first['origin'], first['destination'])
        if pair:
            candidates.append((run['stops'][pair[0]]['departure'], run['id'], run, pair))
    candidates.sort(key=lambda c: (c[0], c[1]))
    position = next((n for n, c in enumerate(candidates) if c[1] == trip_id), None)
    if position is None:   # 기준 열차가 범위에 없으면 출발 시각으로 자리를 찾는다
        target = (sum(c[0] < reference for c in candidates) - 1 if step == 'prev'
                  else sum(c[0] <= reference for c in candidates))
    else:
        target = position - 1 if step == 'prev' else position + 1
    if not 0 <= target < len(candidates):
        return {'as_of': now.isoformat(), 'trip': None,
                'reason': '더 이전 열차가 없어요.' if step == 'prev' else '더 다음 열차가 없어요.'}
    _, _, run, (i, j) = candidates[target]
    chosen = [leg(run, i, j)]
    departed = not run['stops'][i]['can_board'] or run['stops'][i]['departure'] < now.timestamp()

    # 나머지 구간: 환승 시간을 지켜 탈 수 있는 가장 빠른 열차 (이미 출발한 것으로 보이는 열차도 포함, 시각만 본다)
    policy = TransferPolicy(extra * 60, overrides, boarding)
    for previous, item in zip(legs, legs[1:]):
        last = chosen[-1]
        ready = last['arrive_ts'] + policy.get(item['origin'], previous['line'], item['line'],
                                               previous['direction'], item['direction'])['total_seconds']
        best = None
        for run in predicted:
            if run['line'] != item['line'] or run['direction'] != item['direction']:
                continue
            pair = stop_pair(run, item['origin'], item['destination'], ready)
            if pair and (best is None or run['stops'][pair[0]]['departure'] < best[0]):
                best = (run['stops'][pair[0]]['departure'], run, pair)
        if best is None:
            return {'as_of': now.isoformat(), 'trip': None,
                    'reason': f"{STATIONS[item['origin']]['name']}에서 이어 탈 열차가 없어요."}
        chosen.append(leg(best[1], *best[2]))

    summarizer = Search([], policy, now.timestamp(), deadline or now.timestamp())
    trip = summarizer.summarize(chosen)
    trip['slack_minutes'] = math.floor((deadline - trip['arrive_ts']) / 60) if deadline else None
    return {'as_of': now.isoformat(), 'trip': trip, 'departed': departed}
