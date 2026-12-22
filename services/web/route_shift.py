"""보고 있는 경로의 열차를 다루는 두 기능. 둘 다 같은 노선·방향·승하차역(같은 길)을 유지한다.

shift_route (이전차·다음차): 첫 열차만 한 대 앞·뒤로 옮기고, 환승 뒤 구간은 환승 시간을 지켜 탈 수 있는 가장 빠른 열차로 다시 잇는다.
  around=N이면 앞뒤 N대씩을 한 번에 돌려준다 (화면이 미리 받아 두고 누르면 바로 보여준다).
  추천 계산은 '지금 탈 수 있는' 열차만 보지만(prediction.close_passed_boardings), 실제로는 그 앞 열차를 탔을 수도 있어서
  이전차는 이미 출발한 것으로 보이는 열차도 보여주고 departed로 표시한다.

track_route (실시간 따라가기): 경로에 들어 있는 바로 그 열차들의 실시간 시각으로 다시 계산한다. 다른 열차로 바꾸는 건
  지연 때문에 환승을 놓치게 될 때뿐이다. 환승마다 세 가지를 같이 돌려준다:
    earlier - 한 대 앞: 타고 온 열차가 도착한 뒤 떠나는 열차 (뛰어서 탔을 수도 있어 걷는 시간이 모자라도 보여준다)
    planned - 지금 경로의 환승 열차 (놓치게 되면 다음 열차로 바뀌고 missed)
    later   - 놓치면 탈 다음 열차
  사용자가 실제로 탄 열차를 고르면(picked) 도착 뒤에 떠나는 열차면 그대로 쓰고, 그 뒤 구간을 다시 잇는다.
  고른 열차가 예정이 되므로 다시 한 대 앞이 earlier로 나와, 두 대 앞을 탔어도 한 번씩 눌러 맞출 수 있다.
  환승이 밀렸으면(놓쳤거나 더 늦은 열차를 골랐으면) 그 환승역부터 목적지까지 길을 다시 찾아, 다른 노선이
  DETOUR_MIN_SECONDS 이상 빠를 때만 detour로 알려준다. 사용자가 고르면 화면이 그 환승역부터 경로를 바꿔 다시 보낸다.
"""
from collections import defaultdict
from datetime import datetime, timedelta
import math

from journey_search import Search, leg
from raptor import RaptorSearch
from planner import KST, integer, timestamp
from prediction import apply_live
from timetable_data import LINES, STATIONS, base_runs
from transfers import TransferPolicy
from live_data import live_snapshot, history_days_between

WINDOW = 3 * 3600   # 기준 열차 앞뒤로 이 범위의 열차만 본다
MAX_LEGS = 6
LIVE_BASIS = {'live_position', 'live_eta', 'live_projection'}
DETOUR_MIN_SECONDS = 120   # 다른 길이 이만큼은 빨라야 알려준다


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
        trip_id = item.get('trip_id')
        legs.append({'line': line, 'direction': direction, 'origin': origin, 'destination': destination,
                     'trip_id': trip_id if isinstance(trip_id, str) else None, 'picked': item.get('picked') is True})
    return legs


def transfer_policy(payload):
    extra = integer(payload.get('transfer_extra_minutes', 1), 0, 20, '환승 추가 여유')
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
    return TransferPolicy(extra * 60, overrides, boarding)


def deadline_of(payload):
    if not payload.get('deadline'):
        return None
    try:
        return timestamp(payload['deadline']).timestamp()
    except (ValueError, TypeError):
        raise ValueError('목표 도착 시각을 확인해 주세요.') from None


def live_runs(runs, reference, now, feed, lines=None):
    """기준 시각 앞뒤 열차에 실시간·과거 지연을 반영. (line, direction) → 운행 목록으로 묶어 돌려준다.
    lines를 주면 그 노선만 (지연 붙이기가 계산 대부분이라 전체 노선이면 서버에서 몇 초 걸렸다, 12/22)."""
    relevant = [r for r in runs if (lines is None or r['line'] in lines) and r['stops'][-1]['arrival'] >= reference - WINDOW
                and r['stops'][0]['departure'] <= reference + 2 * WINDOW]
    if feed is None:
        start = datetime.fromtimestamp(reference, KST)
        feed = live_snapshot(history_days=history_days_between(start, start + timedelta(hours=4)))
    predicted, _ = apply_live(relevant, feed, now)
    return group_runs(predicted), feed


def candidates(by_line, item, after=-math.inf):
    """item 구간(같은 노선·방향, 출발역→내릴 역)을 가는 열차를 출발 순서로: (출발 시각, id, run, (i, j))."""
    found = []
    for run in by_line.get((item['line'], item['direction']), ()):
        pair = stop_pair(run, item['origin'], item['destination'], after)
        if pair:
            found.append((run['stops'][pair[0]]['departure'], run['id'], run, pair))
    found.sort(key=lambda c: (c[0], c[1]))
    return found


def transfer(policy, previous, item):
    return policy.get(item['origin'], previous['line'], item['line'], previous['direction'], item['direction'])


def connect(by_line, legs, chosen, policy):
    """chosen(앞 구간들)에 이어 나머지 구간을 환승 시간을 지켜 탈 수 있는 가장 빠른 열차로. 못 이으면 (None, 막힌 구간 번호)."""
    chosen = list(chosen)
    for k in range(len(chosen), len(legs)):
        ready = chosen[-1]['arrive_ts'] + transfer(policy, legs[k - 1], legs[k])['total_seconds']
        found = candidates(by_line, legs[k], ready)
        if not found:
            return None, k
        _, _, run, (i, j) = found[0]
        chosen.append(leg(run, i, j))
    return chosen, None


def summary(chosen, policy, now, deadline):
    trip = Search([], policy, now.timestamp(), deadline or now.timestamp()).summarize(chosen)
    trip['slack_minutes'] = math.floor((deadline - trip['arrive_ts']) / 60) if deadline else None
    return trip


def service_runs(payload):
    try:
        date = datetime.fromisoformat(str(payload.get('service_date'))).date()
    except (ValueError, TypeError):
        raise ValueError('기준 열차 정보를 확인해 주세요.') from None
    return base_runs(date.isoformat())[0]


def shift_route(payload, now=None, runs=None, feed=None):
    now = now or datetime.now(KST)
    legs = pattern(payload)
    step, around = payload.get('step'), payload.get('around')
    if around is not None:
        around = integer(around, 1, 5, '앞뒤 열차 수')
    elif step not in ('prev', 'next'):
        raise ValueError('이전차·다음차를 확인해 주세요.')
    trip_id = payload.get('trip_id')
    try:
        reference = timestamp(payload.get('board_at', '')).timestamp()
    except (ValueError, TypeError):
        raise ValueError('기준 열차 정보를 확인해 주세요.') from None
    deadline = deadline_of(payload)
    policy = transfer_policy(payload)
    if runs is None:
        runs = service_runs(payload)
    by_line, _ = live_runs(runs, reference, now, feed, {l['line'] for l in legs})

    # 첫 구간: 같은 노선·방향으로 출발역→내릴 역을 가는 열차를 출발 순서로 세우고 기준 열차의 앞/뒤를 고른다
    found = candidates(by_line, legs[0])
    position = next((n for n, c in enumerate(found) if c[1] == trip_id), None)

    def target(direction, k):   # 기준 열차에서 k대 앞(prev)·뒤(next)의 자리
        if position is None:   # 기준 열차가 범위에 없으면 출발 시각으로 자리를 찾는다
            return (sum(c[0] < reference for c in found) - k if direction == 'prev'
                    else sum(c[0] <= reference for c in found) + k - 1)
        return position - k if direction == 'prev' else position + k

    def build(n):
        _, _, run, (i, j) = found[n]
        departed = not run['stops'][i]['can_board'] or run['stops'][i]['departure'] < now.timestamp()
        # 나머지 구간: 환승 시간을 지켜 탈 수 있는 가장 빠른 열차 (이미 출발한 것으로 보이는 열차도 포함, 시각만 본다)
        chosen, blocked = connect(by_line, legs, [leg(run, i, j)], policy)
        if chosen is None:
            return {'trip': None, 'reason': f"{STATIONS[legs[blocked]['origin']]['name']}에서 이어 탈 열차가 없어요."}
        trip = summary(chosen, policy, now, deadline)
        trip['transfer_options'] = planned_transfers(by_line, trip, policy)
        return {'trip': trip, 'departed': departed}

    if around is not None:
        trips = []
        for direction, sign in (('prev', -1), ('next', 1)):
            for k in range(1, around + 1):
                n = target(direction, k)
                if 0 <= n < len(found):
                    trips.append({'offset': sign * k, **build(n)})
        return {'as_of': now.isoformat(), 'trips': sorted(trips, key=lambda t: t['offset']),
                'more_before': target('prev', around + 1) >= 0, 'more_after': target('next', around + 1) < len(found)}
    n = target(step, 1)
    if not 0 <= n < len(found):
        return {'as_of': now.isoformat(), 'trip': None,
                'reason': '더 이전 열차가 없어요.' if step == 'prev' else '더 다음 열차가 없어요.'}
    return {'as_of': now.isoformat(), **build(n)}


def track_route(payload, now=None, runs=None, feed=None):
    now = now or datetime.now(KST)
    legs = pattern(payload)
    if not legs[0]['trip_id']:
        raise ValueError('첫 열차 정보를 확인해 주세요.')
    deadline = deadline_of(payload)
    policy = transfer_policy(payload)
    if runs is None:
        runs = service_runs(payload)
    base = next((r for r in runs if r['id'] == legs[0]['trip_id']), None)
    pair = base and stop_pair(base, legs[0]['origin'], legs[0]['destination'])
    if not pair:
        raise ValueError('지금 보고 있는 열차의 시간표를 찾지 못했어요. 경로를 다시 검색해 주세요.')
    reference = base['stops'][pair[0]]['departure']
    by_line, feed = live_runs(runs, reference, now, feed, {l['line'] for l in legs})
    run = next(r for r in by_line[(base['line'], base['direction'])] if r['id'] == base['id'])
    chosen = [leg(run, *pair)]
    transfers = []
    pushed = None   # 처음으로 밀린 환승 구간 번호 (다른 길 찾기 시작점)
    for k in range(1, len(legs)):
        previous, item = chosen[-1], legs[k]
        rule = transfer(policy, legs[k - 1], item)
        arrival = previous['arrive_ts']
        strict = arrival + rule['total_seconds']   # 여유까지 지켜 탈 수 있음
        loose = arrival + rule['walk_seconds']      # 걷기만 하면 탈 수 있음 (빠듯)
        found = candidates(by_line, item, arrival)
        index = next((n for n, c in enumerate(found) if c[1] == item['trip_id']), None) if item['trip_id'] else None
        missed = False
        if item['trip_id'] and (index is None or found[index][0] < (arrival if item['picked'] else strict)):
            index, missed = None, True   # 지연으로 그 열차를 탈 수 없게 됨 → 탈 수 있는 다음 열차
        first = next((n for n, c in enumerate(found) if c[0] >= strict), None)
        if index is None:
            index = first
        if index is None:
            return {'as_of': now.isoformat(), 'trip': None, 'live': live_info(feed),
                    'reason': f"{STATIONS[item['origin']]['name']}에서 이어 탈 열차가 없어요."}
        if rule['basis'] != 'same_train':   # 같은 열차가 번호만 바뀌는 곳은 고를 게 없다
            options = options_at(by_line, legs, chosen, found, index, policy, strict, loose)
            transfers.append({'leg_index': k, 'station': item['origin'], 'missed': missed, 'options': options})
            if pushed is None and (missed or index > first) and found[index][0] >= now.timestamp():
                pushed = k
        _, _, run, (i, j) = found[index]
        chosen.append(leg(run, i, j))
    trip = summary(chosen, policy, now, deadline)
    return {'as_of': now.isoformat(), 'trip': trip, 'transfers': transfers, 'live': live_info(feed),
            'detour': pushed and detour(live_runs(runs, reference, now, feed)[0], legs, chosen, pushed, policy, now, deadline),
            'live_legs': [l['basis'] in LIVE_BASIS or l['board_basis'] in LIVE_BASIS for l in trip['legs']]}


def detour(by_line, legs, chosen, k, policy, now, deadline):
    """k번째 환승역에 내린 시각부터 목적지까지 가장 빨리 가는 길. 지금 길보다 DETOUR_MIN_SECONDS 이상 빠르고
    노선이 다를 때만 돌려준다. 한계: 타고 온 열차에 그대로 남아 더 가는 길은 보지 않는다(환승으로만 본다)."""
    arrival, previous = chosen[k - 1]['arrive_ts'], legs[k - 1]
    runs = [run for values in by_line.values() for run in values]
    search = RaptorSearch(runs, policy, arrival, arrival + WINDOW)
    journeys = search._journeys(legs[k]['origin'], legs[-1]['destination'], False, 0, previous['line'], previous['direction'])
    if not journeys:
        return None
    best = min(journeys, key=lambda found: (found[-1]['arrive_ts'], len(found)))
    saved = chosen[-1]['arrive_ts'] - best[-1]['arrive_ts']
    same = [(l['line'], l['origin'], l['destination']) for l in legs[k:]]
    if saved < DETOUR_MIN_SECONDS or [(l['line_id'], l['origin'], l['destination']) for l in best] == same:
        return None
    trip = summary(chosen[:k] + best, policy, now, deadline)
    return {'leg_index': k, 'station': legs[k]['origin'], 'saved_minutes': math.floor(saved / 60),
            'arrive_at': trip['arrive_at'], 'lines': [l['line_id'] for l in trip['legs'][k:]],
            'legs': [{'line_id': l['line_id'], 'direction': l['direction'], 'origin': l['origin'],
                      'destination': l['destination'], 'trip_id': l['trip_id']} for l in trip['legs'][k:]]}


def options_at(by_line, legs, chosen, found, index, policy, strict, loose):
    """len(chosen)번째 구간으로 갈아탈 때의 세 칸. found는 내린 뒤 떠나는 열차들(candidates), index는 예정 열차."""
    earlier = index - 1 if index > 0 else None   # found는 모두 도착 뒤 출발: 뛰어서 탔을 수도 있다
    later = index + 1 if index + 1 < len(found) else None
    options = []
    for role, n in (('earlier', earlier), ('planned', index), ('later', later)):
        if n is None:
            continue
        departure, run_id, run, (i, j) = found[n]
        rest, _ = connect(by_line, legs, chosen + [leg(run, i, j)], policy)
        options.append({'role': role, 'trip_id': run_id,
                        'board_at': datetime.fromtimestamp(departure, KST).isoformat(),
                        'arrive_at': datetime.fromtimestamp(rest[-1]['arrive_ts'], KST).isoformat() if rest else None,
                        'tight': departure < strict, 'margin_seconds': round(departure - loose)})
    return options


def planned_transfers(by_line, trip, policy):
    """검색·이전차 결과 경로의 환승 칸 (실시간 따라가기 결과가 오기 전에 바로 보이게). trip은 summarize 결과."""
    legs = [{'line': l['line_id'], 'direction': l['direction'], 'origin': l['origin'], 'destination': l['destination']}
            for l in trip['legs']]
    transfers = []
    for k in range(1, len(legs)):
        rule = transfer(policy, legs[k - 1], legs[k])
        if rule['basis'] == 'same_train':
            continue
        arrival = trip['legs'][k - 1]['arrive_ts']
        found = candidates(by_line, legs[k], arrival)
        index = next((n for n, c in enumerate(found) if c[1] == trip['legs'][k]['trip_id']), None)
        if index is None:
            continue
        transfers.append({'leg_index': k, 'station': legs[k]['origin'], 'missed': False,
                          'options': options_at(by_line, legs, trip['legs'][:k], found, index, policy,
                                                arrival + rule['total_seconds'], arrival + rule['walk_seconds'])})
    return transfers


def group_runs(runs):
    by_line = defaultdict(list)
    for run in runs:
        by_line[(run['line'], run['direction'])].append(run)
    return by_line


def live_info(feed):
    return {'available': bool(feed.get('available')), 'collected_at': feed.get('collected_at')}
