"""Actual timetable + fresh real-time ETA + forward/backward route search."""
from datetime import datetime,timedelta
import math
import time

from timetable_data import KST,STATIONS,LINES,base_runs,day_kind
from prediction import apply_live
from transfers import TransferPolicy
from raptor import selected_search
from live_data import live_snapshot, history_days_between

Search = selected_search()  # RAPTOR; SEARCH_ENGINE=legacy for the previous search

# 실시간 지연은 수집 시간에만 들어온다 (평일, config/collector.json 수집 시간대와 같게)
COLLECTION_HOURS=(('06:30','09:30'),('17:30','20:30'))
COLLECTION_NOTE='실시간 지연은 평일 06:30–09:30, 17:30–20:30에 반영돼요. 지금은 시간표 기준이에요.'


def collecting(now):
    clock=now.strftime('%H:%M')
    return day_kind(now.date())=='평일' and any(a<=clock<b for a,b in COLLECTION_HOURS)


LIMIT_DAYS=7                  # 목표 도착 시각은 지금부터 7일 이내
WINDOW=timedelta(hours=4)     # 목표 시각에서 거슬러 볼 열차 범위. 가장 긴 경로(소요산→신창 약 3시간 반)보다 길게


def timestamp(value):
    dt=datetime.fromisoformat(value)
    return dt.replace(tzinfo=KST) if dt.tzinfo is None else dt.astimezone(KST)


def integer(value,low,high,name):
    try:
        n=float(value)
        if isinstance(value,bool) or not math.isfinite(n) or not n.is_integer() or not low<=n<=high: raise ValueError()
        return int(n)
    except (ValueError,TypeError): raise ValueError(f'{name}: {low}~{high} 사이 정수를 입력해 주세요.') from None


def recommend(payload,now=None,runs=None,feed=None):
    started=time.monotonic();now=now or datetime.now(KST)
    origin,destination=payload.get('origin'),payload.get('destination')
    if origin not in STATIONS or destination not in STATIONS: raise ValueError('출발역과 도착역을 목록에서 선택해 주세요.')
    if origin==destination: raise ValueError('출발역과 도착역을 다르게 선택해 주세요.')
    # 시각 기준: arrive(기본) = 목표 도착 시각까지 언제 출발할지, depart = 그 시각에 출발하면 언제 도착할지
    mode=payload.get('time_mode','arrive')
    if mode not in ('arrive','depart'): raise ValueError('시각 기준(출발/도착)을 확인해 주세요.')
    if mode=='depart':
        try: depart=timestamp(payload.get('depart_at',''))
        except (ValueError,TypeError): raise ValueError('출발 시각을 확인해 주세요.') from None
        if depart>now+timedelta(days=LIMIT_DAYS): raise ValueError(f'출발 시각은 현재 이후 {LIMIT_DAYS}일 이내로 설정해 주세요.')
        deadline=None
        start=max(now,depart)   # 이미 지난 시각은 '지금 출발'로 본다
        end=start+WINDOW
    else:
        try: deadline=timestamp(payload.get('deadline',''))
        except (ValueError,TypeError): raise ValueError('목표 도착 시각을 확인해 주세요.') from None
        if not now<deadline<=now+timedelta(days=LIMIT_DAYS): raise ValueError(f'목표 도착 시각은 현재 이후 {LIMIT_DAYS}일 이내로 설정해 주세요.')
        # 탐색 시작 = 현재와 '목표 WINDOW 전' 중 늦은 쪽. 먼 날짜도 그 시각 근처 열차만 본다 (가까우면 지금과 같다).
        start=max(now,deadline-WINDOW)
        end=max(deadline,start+WINDOW)
    # 웹 시간표는 평일만 있다(scripts/sync_web_timetable.py): 주말·공휴일은 빈 결과 대신 이유를 알려준다.
    # 운행일은 새벽 6시 전이면 전날 (자정 넘은 막차). 공휴일은 config/collector.json day_type_overrides
    moment=deadline or start
    if day_kind((moment-timedelta(days=1 if moment.hour<6 else 0)).date())!='평일':
        raise ValueError('평일 출퇴근 서비스라 주말·공휴일은 지원하지 않아요.')
    safety=integer(payload.get('safety_minutes',5),0,30,'도착 여유')
    extra=integer(payload.get('transfer_extra_minutes',1),0,20,'환승 추가 여유')
    boarding=integer(payload.get('boarding_seconds',30),0,120,'승차 여유(초)')
    skip=integer(payload.get('skip_trains',0),0,2,'탑승 시 보내는 열차 수')
    maximum=integer(payload.get('max_transfers',3),0,4,'최대 환승 횟수')
    allow=payload.get('allow_transfer',True)
    if not isinstance(allow,bool): raise ValueError('환승 허용 여부를 확인해 주세요.')
    if not allow: maximum=0
    raw=payload.get('transfer_overrides',{})
    if not isinstance(raw,dict) or len(raw)>100: raise ValueError('환승시간 입력을 확인해 주세요.')
    overrides={}
    for key,value in raw.items():
        parts=key.split(':')
        if len(parts) not in (3,5) or parts[0] not in STATIONS or parts[1] not in LINES or parts[2] not in LINES:
            raise ValueError('환승역과 노선을 확인해 주세요.')
        overrides[key]=integer(value,0,3600,'환승 이동시간(초)')
    quality=[]
    if runs is None:
        runs=[];day=start.date()-timedelta(days=1 if start.hour<6 else 0)
        while day<=(deadline or end).date():
            values,meta=base_runs(day.isoformat());runs.extend(values);quality.append({'date':day.isoformat(),**meta})
            day+=timedelta(days=1)
    if feed is None: feed=live_snapshot(history_days=history_days_between(start,end))
    # A query gets one immutable real-time snapshot, so its routes are comparable.
    relevant=[r for r in runs if r['stops'][-1]['arrival']>=start.timestamp() and r['stops'][0]['departure']<=end.timestamp()]
    predicted,stats=apply_live(relevant,feed,now)
    policy=TransferPolicy(extra*60,overrides,boarding)
    forward=Search(predicted,policy,start.timestamp(),(start+WINDOW).timestamp(),maximum,skip)
    earliest=forward.search(origin,destination)
    latest=safe=[]
    if deadline:
        reverse=Search(predicted,policy,start.timestamp(),deadline.timestamp(),maximum,skip)
        latest=reverse.search(origin,destination,backwards=True)
        safe=reverse.search(origin,destination,backwards=True,safety_seconds=safety*60) if safety else latest
    for result in earliest+latest+safe:
        # 출발 기준에는 목표 도착이 없어 '몇 분 일찍 도착'을 계산하지 않는다
        result['slack_minutes']=math.floor((deadline.timestamp()-result['arrive_ts'])/60) if deadline else None
    # '환승 적게': 도착 기준은 '추천 (N분 여유)' 경로들 중 환승이 가장 적고 늦게 출발하는 것(12/23 사용자 결정),
    # 출발 기준은 '가장 빨리 도착' 경로들 중 환승이 가장 적고 빨리 도착하는 것. 목표를 못 맞추면 빠른 경로에서 고른다
    if deadline and (safe or latest):
        low_transfer=min(safe or latest,key=lambda x:(x['transfers'],-x['board_ts']),default=None)
    else:
        low_transfer=min(earliest,key=lambda x:(x['transfers'],x['arrive_ts']),default=None)
    # 환승마다 '이전 열차·예정·다음 열차' 칸을 결과에 같이 담는다 (실시간 따라가기 결과를 기다리지 않고 바로 보이게)
    from route_shift import group_runs,planned_transfers
    by_line=group_runs(predicted)
    for result in {id(r):r for r in earliest[:5]+latest[:5]+safe[:5]}.values():
        result['transfer_options']=planned_transfers(by_line,result,policy)
    covered=sorted({r['line'] for r in runs})
    station_sets={line:{s['station'] for run in runs if run['line']==line for s in run['stops']} for line in covered}
    partial=[{'id':line,'name':LINES[line]['name'],'stations':len(ids),'map_stations':len(LINES[line]['stations'])} for line,ids in station_sets.items() if len(ids)<len(LINES[line]['stations'])]
    missing=[line['name'] for line in LINES.values() if line['id'] not in covered]
    warnings=[]
    # 수집 시간 밖에는 실시간이 없는 게 정상이라 '실패' 대신 언제 반영되는지 안내한다
    if not feed.get('available'): warnings.append('실시간 조회 실패: 현재 결과는 실제 시간표 기준입니다.' if collecting(now) else COLLECTION_NOTE)
    elif not stats['used_anchors']: warnings.append('현재 시간표 열차에 안전하게 연결된 최신 도착예정 정보가 없어 시간표 기준으로 계산했습니다.')
    if missing: warnings.append('시간표 미확보 또는 해당 운행일 데이터 없음: '+', '.join(missing))
    for part in partial:
        if part['id'] in STATIONS[origin]['lines'] or part['id'] in STATIONS[destination]['lines']:
            warnings.append(f"{part['name']}은 지도 {part['map_stations']}개 역 중 {part['stations']}개 역의 유효한 시간표만 확보돼 일부 운행이 탐색에서 빠질 수 있습니다.")
    if skip: warnings.append(f'각 탑승에서 앞의 {skip}대를 보내는 사용자 시나리오입니다. 실시간 혼잡도 측정값이 아닙니다.')
    status=('ok' if latest else 'unreachable' if earliest else 'no_data') if deadline else ('ok' if earliest else 'no_data')
    return {'mode':'realtime_timetable','as_of':now.isoformat(),'deadline':deadline.isoformat() if deadline else None,
        'time_mode':mode,'depart_at':start.isoformat() if mode=='depart' else None,
        'origin':origin,'destination':destination,'status':status,
        'recommended':safe[0] if safe else None,'latest':latest[0] if latest else None,
        'earliest':earliest[0] if earliest else None,'fewer_transfers':low_transfer,
        'routes':{'fastest':earliest[:5],'latest':latest[:5],'recommended':safe[:5]},
        'alternatives':safe[1:4],'safety_minutes':safety,'warnings':warnings,
        'coverage':{'line_ids':covered,'missing_lines':missing,'partial_lines':partial,'quality':quality},
        'live':{'available':bool(feed.get('available')),'collected_at':feed.get('collected_at'),**stats},
        'historical':{'resolution':'scheduled_minute','stat_date':feed.get('historical_stat_date'),
                      'profiles':len(feed.get('historical_delay_rows',feed.get('historical_delays',[])))},
        'calculation_ms':round((time.monotonic()-started)*1000),
        'assumptions':['실제 시간표의 운행 열차를 사용합니다.',
            '현재 도착예정 시각과 시간표 차이를 해당 열차 후속 구간에 유지하는 초기 추정입니다.',
            '환승은 공식 최단 이동시간 또는 명시한 가정에 추가 여유를 더합니다.',
            '실시간 승강장 대기열·탑승 실패 횟수는 미확보이며 혼잡 대기는 사용자 시나리오입니다.',
            '최대 환승 횟수와 상태별 대안 수를 제한한 탐색이며 전체 경로의 전역 최적해를 보장하지 않습니다.']}
