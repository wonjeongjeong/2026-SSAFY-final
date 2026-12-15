"""전국도시철도운행정보 표준데이터(XLSX, 국가철도공단·공공데이터포털)를 고정 시간표(static_timetable)로 적재한다.

왜 필요한가
  매일 받는 공공데이터포털 시간표 API는 서울교통공사 1~8호선만 준다. 이 파일에는 나머지 수집 노선
  (9호선·공항철도·경의중앙·경춘·수인분당·신분당·경강·서해·우이신설·신림선)의 열차별 정차역·시각이 있다.

방향 대신 종착역으로 짝짓는다
  이 파일에는 상행/하행 칸이 없다. 대신 열차마다 기점·종점이 있고, 실시간 위치 API에도 종착역(statnTnm)이 있다.
  그래서 direction='*'로 저장하고, 짝지을 때 "같은 열차번호 + 같은 역 + 같은 종착역"을 요구한다(derive.DelayMatcher).
  기점(dptreStnNm)도 저장하므로 "운행 시작역 도착은 지연에서 제외" 규칙이 그대로 적용된다.

파일 형식 두 가지 (2026-06-30 파일로 확인)
  - 코레일 노선: 한 행 = 한 정차역. 도착·출발 시각이 엑셀 시각 값(초 단위까지)
  - 그 밖: 한 행 = 한 열차. 정차역 '001-신설동+002-보문+…', 시각 '001-05:31+…'(분 단위, 빈 시각은 ':' 또는 '00:00')
    공항철도는 시각이 '001+06:00+002+06:45'처럼 '+'로만 이어지고 도착 칸이 비어 있다(출발 시각만).
열차번호는 앞 글자(K·E·C·A·B)와 앞자리 0을 떼서 숫자만 저장한다(원래 번호는 payload.trainNoRaw).
위치 API 번호도 같은 방식으로 맞춰 비교한다.
"""
from __future__ import annotations

from datetime import date as Date, timedelta
import hashlib
from pathlib import Path
import re

from .config import now
from .korail import read_sheets, station_name
from .storage import dumps, identity

# 파일의 노선명 → 수집 노선 이름. 1~8호선(매일 받는 API 시간표가 있음)과 수집하지 않는 노선은 넣지 않는다.
LINES = {
    '서울 도시철도 9호선': '9호선', '인천국제공항선': '공항철도', '경의중앙선': '경의중앙선', '경춘선': '경춘선',
    '수인분당선': '수인분당선', '신분당선': '신분당선', '경강선': '경강선', '서해선': '서해선',
    '수도권 경량도시철도 우이신설선': '우이신설선', '수도권 경량도시철도 신림선': '신림선',
}
WILDCARD = '*'


def train_key(value):
    """'K2201' → '2201', 'B065' → '65', 1001.0 → '1001'. 위치 API 번호에도 같은 함수를 쓴다."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    digits = re.sub(r'\D', '', str(value or ''))
    return digits.lstrip('0') or ('0' if digits else '')


normalize_train = train_key
UNKNOWN_DIRECTION = WILDCARD


def unpack(text):
    """'001-성수+002-용답' → [('001','성수'), …],  '001+06:00+002+06:45' → [('001','06:00'), …]"""
    text = str(text or '')
    if re.match(r'[A-Z]?\d+-', text):
        return [(code, value.strip()) for code, value in re.findall(r'([A-Z]?\d+)-([^+]*)', text)]
    parts = text.split('+')
    return list(zip(parts[0::2], parts[1::2]))


def day_types(label):
    """'평일' / '토요일+공휴일' 등 → 적재할 요일 유형(평일/휴일). 토요일만인 것은 휴일 시간표와 다를 수 있어 넣지 않는다."""
    label = str(label or '')
    kinds = set()
    if '평일' in label:
        kinds.add('평일')
    if any(word in label for word in ('휴일', '공휴일', '일요일', '주말')):
        kinds.add('휴일')
    return kinds


def as_date(value):
    if isinstance(value, (int, float)):
        return (Date(1899, 12, 30) + timedelta(days=int(value))).isoformat()
    match = re.match(r'(\d{4})-?(\d{2})-?(\d{2})', str(value or ''))
    return '-'.join(match.groups()) if match else None


def seconds_of(value):
    """엑셀 시각(하루 비율) 또는 'H:MM' 글자 → 초. 빈 시각은 None."""
    if isinstance(value, (int, float)):
        return round(float(value) * 86400) % 86400
    match = re.fullmatch(r'\s*(\d{1,2})\s*:\s*(\d{2})\s*', str(value or ''))
    if not match:
        return None
    h, m = int(match[1]), int(match[2])
    return None if (h, m) == (0, 0) else h * 3600 + m * 60


def packed(text):
    """'001-05:31+002-5:33' 또는 '001+06:00+002+06:45' → {'001': 초}."""
    out = {}
    for code, h, m in re.findall(r'([A-Z]?\d+)[-+]\s*(\d{1,2})\s*:\s*(\d{2})', str(text or '')):
        value = seconds_of(f'{h}:{m}')
        if value is not None:
            out[code] = value
    return out


def clock(seconds):
    return f'{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}'


def unwrap_midnight(stops):
    """자정을 넘는 열차: 시각이 앞 정차역보다 12시간 넘게 작아지면 24시간을 더한다(시간표는 24~29시 허용)."""
    previous, out = None, []
    for station, arrival, departure in stops:
        fixed = []
        for value in (arrival, departure):
            if value is not None and previous is not None and value < previous - 12 * 3600:
                value += 86400
            if value is not None:
                previous = value
            fixed.append(value)
        out.append((station, *fixed))
    return out


def parse(path):
    """→ {(노선, 열차번호원문, 요일표기): dict(line, train, origin, destination, kind, valid_from, stops=[(역, 도착초, 출발초)])}"""
    runs = {}
    for _, rows in read_sheets(path):
        for _, cells in rows[1:]:
            line = LINES.get(cells.get(3))
            if not line:
                continue
            raw = cells.get(1)
            raw = str(int(raw)) if isinstance(raw, float) and raw.is_integer() else str(raw or '').strip()
            key = (line, raw, cells.get(7))
            run = runs.setdefault(key, dict(
                line=line, train=raw, label=cells.get(7), kind=cells.get(6),
                origin=station_name(line, cells.get(4)), destination=station_name(line, cells.get(5)),
                valid_from=as_date(cells.get(13)), stops=[]))
            stations = str(cells.get(8) or '')
            if re.match(r'[A-Z]?\d+-', stations):        # 한 행 = 한 열차
                codes = re.findall(r'([A-Z]?\d+)-([^+]+)', stations)
                arrive, depart = packed(cells.get(9)), packed(cells.get(10))
                for code, name in codes:
                    run['stops'].append((station_name(line, name.strip()), arrive.get(code), depart.get(code)))
            else:                                          # 한 행 = 한 정차역
                run['stops'].append((station_name(line, stations), seconds_of(cells.get(9)), seconds_of(cells.get(10))))
    return runs


def load_standard_timetable(store, path):
    """XLSX 하나를 적재한다. 같은 파일을 다시 넣으면 같은 행은 건너뛴다(event_id 고정)."""
    path = Path(path)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    loaded_at = now().isoformat()
    runs = parse(path)
    # 숫자만 남긴 번호가 같은 노선·요일에서 겹치면 짝짓기가 모호해진다. 겹치는 열차는 넣지 않고 보고한다.
    seen, clashes = {}, set()
    for (line, raw, label), run in runs.items():
        for kind in day_types(label):
            other = seen.setdefault((line, kind, train_key(raw)), raw)
            if other != raw:
                clashes.add((line, kind, train_key(raw)))
    report = {}
    with store.db:
        for (line, raw, label), run in runs.items():
            stops = unwrap_midnight(run['stops'])
            for kind in day_types(label):
                stat = report.setdefault((line, kind), dict(line=line, day_type=kind, valid_from=run['valid_from'],
                                                            trains=0, stops=0, inserted=0, skipped_number_clash=0))
                if (line, kind, train_key(raw)) in clashes:
                    stat['skipped_number_clash'] += 1
                    continue
                stat['trains'] += 1
                for order, (station, arrival, departure) in enumerate(stops):
                    # 도착 시각이 없는 정차역(기점, 공항철도 중간역)은 출발 시각을 쓴다. 종점은 도착 시각만 있다.
                    arrive = arrival if arrival is not None else departure
                    if arrive is None:
                        continue
                    payload = dict(source=path.name, sha256=sha, trainNoRaw=raw, dayLabel=label, runType=run['kind'],
                                   dptreStnNm=run['origin'], arvlStnNm=run['destination'], stnNm=station, order=order)
                    stat['stops'] += 1
                    stat['inserted'] += store.insert('static_timetable', dict(
                        event_id=identity(['standard', sha, line, raw, kind, order, station]),
                        source=path.name, source_sha256=sha, valid_from=run['valid_from'], day_type=kind, line=line,
                        train_no=train_key(raw), station_name=station, direction=WILDCARD,
                        arrival_time=clock(arrive), departure_time=clock(departure) if departure is not None else None,
                        payload_json=dumps(payload), loaded_at=loaded_at))
    return dict(file=path.name, sha256=sha, lines=sorted(report.values(), key=lambda r: (r['line'], r['day_type'])))
