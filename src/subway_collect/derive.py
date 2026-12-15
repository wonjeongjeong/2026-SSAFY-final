"""Arrival observation intervals, then conservative exact-identity timetable matching."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
import json
import re

from .config import DAYS, KST, LINE_IDS, STATION_ALIASES, source_time
from .storage import dumps, identity
from .standard_timetable import WILDCARD, train_key

EXPRESS_TYPES = {'0':'일반', '1':'급행', '7':'특급'}

# 도착 판정 (2026-12-15 개정)
# 위치 API는 정기 스냅샷이 아니라 역 이벤트(진입·도착·출발) 기록이고, recptnDt는 그 이벤트 시각이다.
# 그래서 '도착' 기록 시각을 그대로 실제 도착 시각으로 쓴다. 직전 기록과 몇 초 떨어졌는지는 정확도와 무관하다.
# (예전에는 스냅샷으로 오해해 직전 기록과 90초 넘게 떨어진 도착 39%를 버리고, '하한'을 따로 저장했다. 둘 다 폐지.)
#   - event_observation: 지연 계산에 사용
#   - first_seen: 이번 수집 시간대에 그 열차를 처음 봤는데 이미 '도착' 상태 → 언제 도착했는지 모름, 제외
# "이번 수집 시간대에 처음"의 기준이 4시간: 한 시간대는 3시간이고 시간대 사이는 8시간 넘게 벌어진다.
# (30분으로 두면 공항철도 직통처럼 역 사이가 45분인 열차의 도착이 전부 버려진다.)
FIRST_SEEN_GAP_SECONDS = 4 * 3600
# 위치·도착 저장을 한 번에 하나씩. 그래야 id 순서 = 저장 완료 순서가 되어
# Kafka 전달기와 지연 처리기가 "id > 마지막으로 읽은 id"로 읽어도 빠뜨리는 행이 없다.
POSITION_WRITE_LOCK = 7_001
# bounded_observation은 12/15 이전 규칙으로 저장된 행. 도착 시각은 똑같이 정확하므로 함께 쓴다.
USABLE_ARRIVALS = {'event_observation', 'bounded_observation'}


def arrival_quality(gap):
    """같은 열차의 직전 기록과의 간격(초). 없으면 None."""
    return 'first_seen' if gap is None or gap > FIRST_SEEN_GAP_SECONDS else 'event_observation'


def optional_int(value):
    if value is None or isinstance(value,bool):
        return None
    try:
        return int(str(value))
    except (ValueError,TypeError):
        return None


def save_positions(store, config, rows, current, line):
    inserted = 0
    with store.db:
        store.db.execute('SELECT pg_advisory_xact_lock(?)', (POSITION_WRITE_LOCK,))
        for row in rows:
            observed = source_time(row.get('recptnDt'))
            age = (current - observed).total_seconds() if observed else None
            # 기록 시각(recptnDt)이 있는지만 본다. 받은 시점이 늦었는지는 따지지 않는다.
            quality = 'ok' if age is not None and age >= -5 else 'missing_time'
            train = str(row['trainNo'])
            direction = str(row.get('updnLine', ''))
            event_id = identity([current.date().isoformat(), line, row])
            values = dict(event_id=event_id, date_kst=f'{current:%Y-%m-%d}', dow=DAYS[current.weekday()],
                          session=config.session(current), collected_at=current.isoformat(),
                          observed_at=observed.isoformat() if observed else None, line=line, train_no=train,
                          station_id=str(row['statnId']), station_name=row.get('statnNm'), direction=direction,
                          train_status=str(row.get('trainSttus', '')), quality=quality, payload_json=dumps(row),
                          express_code=str(row['directAt']) if row.get('directAt') is not None else None,
                          train_type=EXPRESS_TYPES.get(str(row.get('directAt'))))
            added = store.insert('positions', values)
            inserted += added
            if not added or quality != 'ok':
                continue
            state_key = 'trajectory:' + identity([f'{current:%Y-%m-%d}', line, train, direction])
            previous = store.get(state_key)
            prev_time = source_time(previous['observed_at']) if previous else None
            if prev_time and observed <= prev_time:
                continue
            # State 1 means arrived. Repeated state 1 is one observation, not a new arrival.
            is_new_arrival = values['train_status'] == '1' and not (
                previous and previous['station_id'] == values['station_id'] and previous['train_status'] in {'1', '2'})
            if is_new_arrival:
                gap = (observed - prev_time).total_seconds() if prev_time else None
                quality = arrival_quality(gap)
                arrival = dict(event_id=identity(['arrival', event_id]), date_kst=values['date_kst'],
                               dow=values['dow'], line=line, train_no=train, station_id=values['station_id'],
                               station_name=values['station_name'], direction=direction, observed_at=observed.isoformat(),
                               quality=quality, destination=row.get('statnTnm'), position_event_id=event_id)
                store.insert('arrivals', arrival)
            # Use same transaction as rows, so a crash cannot advance the trajectory alone.
            store.db.execute('INSERT INTO checkpoints VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                             (state_key, dumps(values)))
    return inserted


def save_arrival_samples(store, config, rows, current):
    """도착정보(일괄)는 위치 기반 도착 시각을 검증하는 샘플이다. 지연 정답으로 쓰지 않는다."""
    names = {code: name for name, code in LINE_IDS.items() if name in config.values['lines']}
    inserted = 0
    with store.db:
        for row in rows:
            line = names.get(str(row.get('subwayId')))
            if not line:
                continue  # 설정에서 제외되었거나 미검증 노선인 행은 원문에만 보존한다.
            observed = source_time(row.get('recptnDt'))
            inserted += store.insert('arrival_samples', dict(
                event_id=identity(['arrival_sample', f'{current:%Y-%m-%d}', row]),
                date_kst=f'{current:%Y-%m-%d}', dow=DAYS[current.weekday()], session=config.session(current),
                collected_at=current.isoformat(), observed_at=observed.isoformat() if observed else None,
                line=line, train_no=str(row.get('btrainNo') or ''), station_id=str(row.get('statnId')),
                station_name=row.get('statnNm'), direction=str(row.get('updnLine', '')),
                arrival_code=str(row.get('arvlCd', '')), payload_json=dumps(row),
                train_type=str(row['btrainSttus']) if row.get('btrainSttus') else None,
                eta_seconds=optional_int(row.get('barvlDt'))))
    return inserted


def schedule_at(date, value):
    if not value:
        return None
    clean = str(value).replace(':', '')
    if not re.fullmatch(r'\d{6}', clean):
        return None
    h, m, s = int(clean[:2]), int(clean[2:4]), int(clean[4:])
    if h > 29 or m > 59 or s > 59:
        return None
    return datetime.fromisoformat(date).replace(tzinfo=KST) + timedelta(hours=h, minutes=m, seconds=s)


def strip_note(name):
    """'천호(풍납토성)' → '천호'. 역 이름 뒤의 괄호 부기만 뗀다."""
    return re.sub(r'\s*\(.*?\)\s*$', '', name or '').strip()


def static_day_type(store, date, config=None):
    """고정 시간표의 요일 유형(평일/휴일). 그 날 API 시간표가 공휴일로 받았으면 평일이라도 휴일로 본다."""
    if config is not None:
        override = config.values.get('day_type_overrides', {}).get(date)
    else:
        path = store.root / 'config' / 'collector.json'
        values = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
        override = values.get('day_type_overrides', {}).get(date)
    if override:
        return '평일' if override == '평일' else '휴일'
    kinds = {r[0] for r in store.db.execute(
        "SELECT DISTINCT day_type FROM timetable WHERE fetched_date=? AND day_type IS NOT NULL AND day_type != '상시'", (date,))}
    if kinds:
        return '평일' if kinds == {'평일'} else '휴일'
    return '평일' if datetime.fromisoformat(date).weekday() < 5 else '휴일'


def timetable_rows(store, date, config=None):
    """그 날 짝지을 시간표 행: 매일 받는 API 시간표 + 그 날 유효한 고정 시간표(노선별 가장 최근 시행본).

    API 시간표가 이미 있는 노선은 고정 시간표를 쓰지 않는다(같은 열차가 두 번 후보가 되지 않게).
    """
    rows = store.db.execute('SELECT event_id, line, train_no, station_name, direction, arrival_time, payload_json '
                            'FROM timetable WHERE fetched_date=?', (date,)).fetchall()
    kind = static_day_type(store, date, config)
    rows += store.db.execute(
        'SELECT s.event_id, s.line, s.train_no, s.station_name, s.direction, s.arrival_time, s.payload_json '
        'FROM static_timetable s JOIN (SELECT line, max(valid_from) AS v FROM static_timetable '
        '  WHERE day_type=? AND valid_from<=? GROUP BY line) m ON s.line=m.line AND s.valid_from=m.v '
        'WHERE s.day_type=? AND s.line NOT IN (SELECT DISTINCT line FROM timetable WHERE fetched_date=? AND line IS NOT NULL)',
        (kind, date, kind, date)).fetchall()
    return rows


def station_resolver(store, date, rows=None):
    """위치 API 역 이름을 그 날 시간표의 역 이름으로 바꾸는 함수를 만든다.

    후보(원래 이름 → 확인된 별칭 → 괄호 부기 제거)를 차례로 보고, 그 날 그 노선 시간표에
    실제로 있는 이름만 받아들인다. 시간표 쪽 이름에 괄호 부기가 붙어 있어도 찾는다.
    끝내 없으면 원래 이름을 그대로 돌려줘서 unmatched_timetable로 남게 한다.
    """
    names = {}
    for line, name in {(r['line'], r['station_name']) for r in (rows if rows is not None else timetable_rows(store, date))}:
        if name:
            names.setdefault(line, {})[name] = name
            names[line].setdefault(strip_note(name), name)
    cache = {}

    def resolve(line, name):
        key = (line, name)
        if key not in cache:
            known = names.get(line, {})
            alias = STATION_ALIASES.get(key) or STATION_ALIASES.get(name) or STATION_ALIASES.get(strip_note(name))
            found = None
            # 표준데이터는 '샛강역'처럼 '역'을 붙이거나(신림선) '서울'처럼 떼기도 한다(공항철도).
            # 그 날 시간표에 실제로 있는 이름만 받아들인다.
            for candidate in (name, alias, strip_note(name), strip_note(alias) if alias else None,
                              name + '역', name[:-1] if name.endswith('역') else None):
                if candidate and candidate in known:
                    found = known[candidate]
                    break
            cache[key] = found or name
        return cache[key]
    return resolve


INFERRED_MAX_SECONDS = 1200


def number_variants(train, line):
    """위치 API 열차번호와 같은 열차일 수 있는 시간표 표기 → 방법 이름. 2026-11-11 실데이터에서 본 것만 둔다.

    - 코레일 운영 열차는 시간표에서 'K'가 붙는다: 3호선 '3257K', 4호선 'K4626', 1호선 '0473' → 'K473'.
    - 2호선은 위치 번호의 앞자리만 다르다: '3308' → '2308', '8359' → '2359' (뒤 세 자리와 종착역이 같음).
    번호를 바꾸는 규칙이므로 혼자서는 쓰지 않고, 종착역이 같고 지연이 20분 이내일 때만 인정한다(match_delays).
    """
    out = {train + 'K': 'korail_k_number', 'K' + train: 'korail_k_number'}
    if train.startswith('0'):
        out['K' + train.lstrip('0')] = 'korail_k_number'
    if line == '2호선' and len(train) == 4 and train.isdigit() and train[0] != '2':
        out['2' + train[1:]] = 'line2_first_digit'
    return out


def canonical_station(line, name):
    """종착역 비교용 이름: 확인된 별칭을 적용하고 괄호 부기를 뗀다. 시간표 역 목록과 무관하게 비교한다."""
    alias = STATION_ALIASES.get((line, name)) or STATION_ALIASES.get(name) or STATION_ALIASES.get(strip_note(name))
    return strip_note(alias or name)


def same_station(line, a, b):
    return bool(a) and bool(b) and canonical_station(line, a) == canonical_station(line, b)


class DelayMatcher:
    """Reusable timetable index. Pure matching happens outside SQLite write locks."""

    def __init__(self, store, date, config=None):
        rows = timetable_rows(store, date, config)
        resolve = station_resolver(store, date, rows)
        stops = defaultdict(list)       # (line, train, station, direction) -> [(row, scheduled, destination, origin)]
        trains = defaultdict(set)       # line -> 시간표 열차번호
        linked = defaultdict(set)       # (line, train) -> 연계 열차번호
        wild = defaultdict(list)        # 방향 없는 표준데이터: (line, 숫자 번호, station) -> [(row, scheduled, destination, origin)]
        for row in rows:
            payload = json.loads(row['payload_json'] or '{}')
            if row['direction'] == WILDCARD:
                wild[(row['line'], row['train_no'], row['station_name'])].append(
                    ({'event_id': row['event_id']}, schedule_at(date, row['arrival_time']),
                     payload.get('arvlStnNm'), payload.get('dptreStnNm')))
                continue
            trains[row['line']].add(row['train_no'])
            if payload.get('lnkgTrainno'):
                linked[(row['line'], row['train_no'])].add(str(payload['lnkgTrainno']))
            stops[(row['line'], row['train_no'], row['station_name'], row['direction'])].append(
                ({'event_id': row['event_id']}, schedule_at(date, row['arrival_time']),
                 payload.get('arvlStnNm'), payload.get('dptreStnNm')))
        self.resolve, self.stops, self.trains, self.linked, self.wild = resolve, stops, trains, linked, wild
        self.directions = defaultdict(set)
        for line, train, station, direction in stops:
            self.directions[(line, train, station)].add(direction)

    def values(self, arrival):
        resolve, stops, trains, linked = self.resolve, self.stops, self.trains, self.linked
        date = arrival['date_kst']
        line, train, direction = arrival['line'], arrival['train_no'], arrival['direction']
        station = resolve(line, arrival['station_name'])
        observed = source_time(arrival['observed_at'])
        terminal = arrival.get('destination') or json.loads(arrival.get('position_payload') or '{}').get('statnTnm')
        destination = terminal or None

        def near(number, need_destination, limit=3600):
            found = []
            for row, scheduled, dest, origin in stops.get((line, number, station, direction), []):
                if scheduled is None or abs((observed - scheduled).total_seconds()) > limit:
                    continue
                if destination and dest and not same_station(line, destination, dest):
                    continue
                if need_destination and not (destination and dest):
                    continue
                found.append((row, scheduled, origin))
            return found

        status, method, candidates = None, None, []
        if arrival['quality'] == 'first_seen':
            status = 'first_seen'
        elif arrival['quality'] not in USABLE_ARRIVALS:
            status = 'unbounded_arrival'   # 2026-12-15 이전 규칙의 left_censored (재분류 전)
        else:
            exact_rows = [(r, s) for r, s, _, _ in stops.get((line, train, station, direction), [])
                          if s is not None and abs((observed - s).total_seconds()) <= 3600]
            candidates, method = near(train, False), 'exact'
            if not candidates:
                variants = {v: m for v, m in number_variants(train, line).items() if v in trains[line]}
                family = [train] + list(variants)
                others = list(variants) + sorted({n for v in family for n in linked.get((line, v), ())} - set(family))
                far = False
                for number in others:
                    # 번호를 바꿔 찾은 짝은 같은 번호·종착역의 다른 회차일 수 있다(예: 1호선 급행은 매시간).
                    # 20분 안이면 인정하고, 그보다 멀면 지연을 확정하지 않고 표시만 한다.
                    hits = near(number, True, INFERRED_MAX_SECONDS)
                    far = far or bool(near(number, True))
                    if hits:
                        candidates += hits
                        method = variants.get(number, 'linked_trainno')
                if not candidates and far:
                    status = 'unverified_large_delay'
                if not candidates and exact_rows and status is None:
                    # 같은 번호가 이 역·방향·시각에 있지만 종착역이 다르다: 다른 회차와 잘못 짝지어질 뻔한 경우
                    status = 'destination_mismatch'
            if status is None and not candidates and destination:
                # 방향 칸이 없는 시간표(표준데이터): 같은 번호 + 같은 역 + 같은 종착역일 때만 짝짓는다.
                candidates = [(r, s, o) for r, s, dest, o in self.wild.get((line, train_key(train), station), [])
                              if s is not None and abs((observed - s).total_seconds()) <= 3600
                              and same_station(line, destination, dest)]
                method = 'terminal_match' if candidates else method
            if status is None:
                if not candidates:
                    # 방향만 다르고 나머지가 맞는 시간표가 있으면 방향 코드 대응이 틀렸다는 신호다. 지연은 확정하지 않는다.
                    other = any(d != direction for d in self.directions.get((line, train, station), ()))
                    status = 'direction_mismatch' if other else 'unmatched_timetable'
                elif len(candidates) != 1:
                    status = 'ambiguous_timetable'
                elif candidates[0][2] and same_station(line, station, candidates[0][2]):
                    # 이 열차의 운행 시작역. 출발 전 정차라 승객이 겪는 지연이 아니다. (종착역 도착은 사용한다)
                    status = 'origin_station'
                else:
                    status = 'matched_observation_interval'
        matched, scheduled = candidates[0][:2] if status == 'matched_observation_interval' else (None, None)
        values = dict(arrival_id=arrival['event_id'], date_kst=date, dow=arrival['dow'],
                      line=arrival['line'], train_no=arrival['train_no'], station_name=station,
                      observed_at=arrival['observed_at'], scheduled_at=scheduled.isoformat() if scheduled else None,
                      delay_seconds=(observed-scheduled).total_seconds() if scheduled else None,
                      match_status=status, timetable_event_id=matched['event_id'] if matched else None,
                      match_method=method if matched else None)
        return values

    def write(self, store, arrivals):
        values = [self.values(arrival) for arrival in arrivals]
        if not values:
            return
        columns = ','.join(values[0])
        marks = ','.join('?' for _ in values[0])
        updates = ','.join(f'{key}=excluded.{key}' for key in values[0] if key != 'arrival_id')
        with store.db:
            store.db.executemany(
                f'INSERT INTO delays ({columns}) VALUES ({marks}) '
                f'ON CONFLICT(arrival_id) DO UPDATE SET {updates}',
                [tuple(value.values()) for value in values])


def arrival_batch(store, date, after=0, limit=250, through=None):
    sql = ('SELECT a.id AS sequence, a.*, p.payload_json AS position_payload FROM arrivals a '
           'LEFT JOIN positions p ON p.event_id=a.position_event_id '
           'WHERE a.date_kst=? AND a.id>?')
    params = [date, after]
    if through is not None:
        sql += ' AND a.id<=?'
        params.append(through)
    return store.db.execute(sql+' ORDER BY a.id LIMIT ?', (*params, limit)).fetchall()


def match_delays(store, date, config=None):
    """Explicit full rebuild, with bounded reads and short write transactions."""
    matcher = DelayMatcher(store, date, config)
    through = store.db.execute('SELECT coalesce(max(id),0) FROM arrivals WHERE date_kst=?', (date,)).fetchone()[0]
    cursor = 0
    while rows := arrival_batch(store, date, cursor, through=through):
        matcher.write(store, rows)
        cursor = rows[-1]['sequence']


def reclassify_arrivals(store, date, config):
    """2026-12-15 이전 규칙의 left_censored 도착을 새 기준으로 다시 분류하고, 그 날 지연을 다시 계산한다.

    직전 관측은 수집기와 같은 기준(같은 운행일·노선·열차·방향의 fresh 위치 중 바로 앞)으로 찾는다.
    원본 positions는 바꾸지 않는다. 여러 번 실행해도 결과가 같다.
    """
    # first_seen도 다시 본다: 2026-12-15 옮기기 때는 30분 기준이었다. 위치 원본이 Parquet으로 간 날짜는
    # 직전 기록을 못 찾아 first_seen 그대로 남는다(예전보다 나빠지지 않음).
    rows = store.db.execute("SELECT event_id, line, train_no, direction, observed_at FROM arrivals "
                            "WHERE date_kst=? AND quality IN ('left_censored','first_seen')", (date,)).fetchall()
    counts = defaultdict(int)
    for row in rows:
        previous = store.db.execute(
            "SELECT observed_at FROM positions WHERE date_kst=? AND line=? AND train_no=? AND observed_at<? "
            "AND direction=? AND observed_at IS NOT NULL ORDER BY observed_at DESC LIMIT 1",
            (date, row['line'], row['train_no'], row['observed_at'], row['direction'])).fetchone()
        gap = (source_time(row['observed_at']) - source_time(previous[0])).total_seconds() if previous else None
        quality = arrival_quality(gap)
        counts[quality] += 1
        with store.db:
            store.db.execute('UPDATE arrivals SET quality=? WHERE event_id=?', (quality, row['event_id']))
    match_delays(store, date, config)
    return dict(counts)
