"""Attach fresh train-specific ETA anchors to actual scheduled train runs."""
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime
import re

from timetable_data import API_IDS,BY_LINE_NAME,KST,STATIONS,normalized,station_id


def parse_time(value):
    try:
        dt=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return (dt.replace(tzinfo=KST) if dt.tzinfo is None else dt).timestamp()
    except (ValueError,TypeError):
        return None


def number_keys(number):
    value=str(number or '').upper()
    result={value}
    # Only recognized prefix variants; identity still requires line, direction,
    # destination and a unique service occurrence in a limited time window.
    if re.fullmatch(r'K?\d+K?',value):
        digits=value.strip('K').lstrip('0') or '0'
        result.update({digits,'K'+digits})
    if re.fullmatch(r'C\d+',value): result.add(value[1:])
    if re.fullmatch(r'X\d+',value): result.add(value[1:].lstrip('0') or '0')
    return result


def close_passed_boardings(copies,index,feed,now_ts,anchors):
    """Uniquely identified physical progress overrides a historical forecast.

    Positions establish progress, not an exact arrival event/ETA. In particular,
    do not guess 2-line prefix substitutions for an unverified position number.
    """
    progress={}
    def keep(run,i,observed,departed,station,number=None):
        old=progress.get(run['id'])
        if old and (observed<old['observed'] or i<old['index']): return
        if old and i==old['index']: departed=departed or old['departed']
        progress[run['id']]={'index':i,'observed':observed,'departed':departed,'station':station,
            'number':number or (old or {}).get('number')}
    for run in copies:
        for i,anchor in anchors.get(run['id'],{}).items():
            if anchor['position']:
                keep(run,i,anchor['observed'],anchor.get('departed',False),run['stops'][i]['station'],anchor.get('number'))
    positions=[(row,90) for row in feed.get('positions',[]) if feed.get('available')]
    positions.extend((row,1800) for row in feed.get('known_positions',[]))
    for row,max_age in positions:
        observed=parse_time(row.get('recptnDt'))
        status=str(row.get('trainSttus'))
        if observed is None or not -5<=now_ts-observed<=max_age or status not in ('0','1','2'): continue
        line=BY_LINE_NAME.get(row.get('line')) or API_IDS.get(str(row.get('subwayId')))
        sid=station_id(line,row.get('statnNm'))
        direction=str(row.get('updnLine'))
        if not sid or direction not in ('0','1'): continue
        verified=row.get('_verified_run')
        numbers=number_keys(row.get('trainNo'))
        if verified:
            verified_observed=parse_time(verified.get('observed_at'))
            if verified_observed is not None and 0<=observed-verified_observed<=1800:
                numbers.update(number_keys(verified.get('number')))
            else: verified=None
        candidates={run['id']:run for key in numbers for run in index.get((line,key),[])}
        matches=[]
        for run in candidates.values():
            if run['direction']!=direction: continue
            if verified:
                verified_station=station_id(line,verified.get('station'))
                verified_schedule=parse_time(verified.get('scheduled_at'))
                if verified_schedule is None or not any(s['station']==verified_station and
                    abs(s['scheduled_arrival']-verified_schedule)<=1 for s in run['stops']): continue
            destination=normalized(row.get('statnTnm'))
            if destination and destination!=normalized(run['destination']): continue
            for i,stop in enumerate(run['stops']):
                scheduled=stop['scheduled_departure'] if status=='2' else stop['scheduled_arrival']
                if stop['station']==sid and abs(observed-scheduled)<=1200:
                    matches.append((run,i))
        if len(matches)==1:
            run,i=matches[0];keep(run,i,observed,status=='2',sid,str(row.get('trainNo') or '') or None)
    closed=0
    for run in copies:
        latest=progress.get(run['id'])
        if not latest: continue
        run['live_progress']=latest
        # 실시간 위치로 같은 열차임을 확인했으면 실시간 열차 번호 (시간표 번호와 다를 수 있다: 9호선·신분당선 등)
        if latest.get('number') and not run.get('live_number'): run['live_number']=latest['number']
        end=latest['index']+(1 if latest['departed'] else 0)
        for stop in run['stops'][:end]:
            if stop['can_board']: closed+=1
            stop['can_board']=False
    return closed


# 열차별 마지막으로 확인된 지연을 이어 쓰는 최대 시간 (초).
# feed['delays']는 90초 안에 도착한 열차만 담아서, 열차가 역 사이를 달리는 동안(보통 2분) 실시간이 끊기고
# 평소 지연(30일 평균)으로 바뀌었다. 15분 = 정상 운행에서 같은 열차의 다음 도착 기록이 들어오는 시간의 99%를 덮는 값
# (12/15~22 평일 도착 36.9만 건: 대부분 노선 9분, 경의중앙·경춘선 12분, 공항철도 15분 안).
# 15분 넘게 확인이 없는 열차는 멈췄거나 운행에서 빠진 경우가 많아 쓰지 않는다.
# 정확도(실제 도착과의 차이 중간값/열에 아홉): 확인 후 5~10분 18초/57초, 10~15분 26초/84초, 평소 지연 56초/248초.
VERIFIED_DELAY_MAX_AGE=900


def apply_live(runs,feed,now):
    now_ts=now.timestamp();index=defaultdict(list)
    historical={}
    history=list(feed.get('historical_delays',[]))
    columns=feed.get('historical_delay_columns',[])
    if columns:
        history.extend(dict(zip(columns,row)) for row in feed.get('historical_delay_rows',[]))
    for item in history:
        try:
            minute=int(item['minute'])
            if not 0<=minute<60: continue
        except (KeyError,TypeError,ValueError): continue
        line=BY_LINE_NAME.get(item.get('line'),item.get('line'))
        key=(line,normalized(item.get('station_name')),
             str(item.get('direction')),item.get('dow'),str(item.get('hour')).zfill(2),f'{minute:02d}')
        historical[key]=item
    copies=[]
    for run in runs:
        stops=[]
        previous_departure=None
        for stop in run['stops']:
            delay=0
            scheduled=datetime.fromtimestamp(stop['arrival'],KST)
            key=(run['line'],normalized(STATIONS[stop['station']]['name']),
                 str(run['direction']),
                 ('MON','TUE','WED','THU','FRI','SAT','SUN')[scheduled.weekday()],
                 scheduled.strftime('%H'),scheduled.strftime('%M'))
            sample=historical.get(key)
            if sample:
                delay=float(sample['delay_seconds'])
            arrival=stop['arrival']+delay
            basis='historical_average' if sample else 'timetable'
            if previous_departure is not None and arrival<previous_departure:
                arrival=previous_departure+1
                basis='historical_projection'
            departure=max(stop['departure']+delay,arrival+(stop['departure']-stop['arrival']))
            stops.append({**stop,'scheduled_arrival':stop['arrival'],'scheduled_departure':stop['departure'],
                'arrival':arrival,'departure':departure,
                'basis':basis,'delay_seconds':round(arrival-stop['arrival']),
                'historical_samples':sample['samples'] if sample else 0})
            previous_departure=departure
        copy={**run,'stops':stops,'live_anchors':0}
        copies.append(copy)
        for key in number_keys(run['number']): index[(run['line'],key)].append(copy)
    anchors=defaultdict(dict)
    stats={'received':len(feed.get('arrivals',[])),'used_anchors':0,'matched_trains':0,'stale':0,'ambiguous':0,'unmatched':0,'past_eta':0}
    observations=list(feed.get('arrivals',[])) if feed.get('available') else []
    for row in feed.get('delays',[]) if feed.get('available') else []:
        if row.get('match_status')!='matched_observation_interval': continue
        try:
            if not -120 <= float(row['delay_seconds']) <= 1200: continue
        except (KeyError,TypeError,ValueError): continue
        line=BY_LINE_NAME.get(row.get('line'))
        observations.append({'subwayId':next((k for k,v in API_IDS.items() if v==line),''),
            'statnNm':row.get('station_name'),'recptnDt':row.get('observed_at'),
            'updnLine':{'0':'상행','1':'하행'}.get(row.get('direction')),
            'btrainNo':row.get('train_no'),'bstatnNm':row.get('destination'),
            '_position':True,'_stream_delay':True,'_scheduled_at':row.get('scheduled_at')})
    # 역 사이를 달리는 열차: stream-api known_positions에 붙은 마지막 확인 지연(_verified_run)을 15분까지 이어 쓴다.
    # 같은 열차라는 확인(시간표 번호·역·예정 시각)이 있는 값만 쓰고, 아래에서 90초 안 도착과 같은 방식으로 짝짓는다.
    for row in feed.get('known_positions',[]) if feed.get('available') else []:
        verified=row.get('_verified_run') or {}
        if not verified.get('number') or not verified.get('scheduled_at'): continue
        line=BY_LINE_NAME.get(row.get('line')) or API_IDS.get(str(row.get('subwayId')))
        observations.append({'subwayId':next((k for k,v in API_IDS.items() if v==line),''),
            'statnNm':verified.get('station'),'recptnDt':verified.get('observed_at'),
            'updnLine':{'0':'상행','1':'하행'}.get(str(row.get('updnLine'))),
            'btrainNo':verified.get('number'),'bstatnNm':row.get('statnTnm'),
            '_position':True,'_stream_delay':True,'_scheduled_at':verified.get('scheduled_at'),
            '_max_age':VERIFIED_DELAY_MAX_AGE})
    for row in feed.get('positions',[]) if feed.get('available') else []:
        if feed.get('source')=='kafka_redis': continue  # use bounded, timetable-verified anchors
        status=str(row.get('trainSttus'))
        if status not in ('1','2'): continue
        line=BY_LINE_NAME.get(row.get('line'))
        observations.append({'subwayId':next((k for k,v in API_IDS.items() if v==line),''),
            'statnNm':row.get('statnNm'),'recptnDt':row.get('recptnDt'),
            'updnLine':{'0':'상행','1':'하행'}.get(str(row.get('updnLine'))),
            'btrainNo':row.get('trainNo'),'bstatnNm':row.get('statnTnm'),
            '_position':True,'_departure':status=='2'})
    for row in observations:
        line=API_IDS.get(str(row.get('subwayId')))
        sid=station_id(line,row.get('statnNm'))
        observed=parse_time(row.get('recptnDt'))
        if observed is None or not -5<=now_ts-observed<=(row.get('_max_age') or (90 if row.get('_stream_delay') else 180)):
            stats['stale']+=1;continue
        try: eta=0 if row.get('_position') else int(row.get('barvlDt'))
        except (ValueError,TypeError): continue
        # Zero is often 'no estimate'; never turn that into a guaranteed arrival.
        if eta<=0 and not row.get('_position'): continue
        predicted=observed+eta
        if predicted<now_ts-15 and not row.get('_stream_delay'):
            stats['past_eta']+=1;continue
        direction={'상행':'0','내선':'0','하행':'1','외선':'1'}.get(row.get('updnLine'))
        candidates={}
        numbers=number_keys(row.get('btrainNo'))
        number=str(row.get('btrainNo') or '')
        if row.get('_stream_delay') and line=='2' and len(number)==4 and number.isdigit() and number[0]!='2':
            numbers.add('2'+number[1:])
        for key in numbers:
            for run in index.get((line,key),[]): candidates[run['id']]=run
        matches=[]
        for run in candidates.values():
            if direction is not None and run['direction']!=direction: continue
            destination=normalized(row.get('bstatnNm'))
            if destination and normalized(run['destination'])!=destination: continue
            express=row.get('btrainSttus')
            if express in ('급행','특급') and not run['express']: continue
            for i,stop in enumerate(run['stops']):
                schedule=stop['scheduled_departure'] if row.get('_departure') else stop['scheduled_arrival']
                if row.get('_stream_delay'):
                    verified=parse_time(row.get('_scheduled_at'))
                    if verified is None or abs(verified-schedule)>1: continue
                if stop['station']==sid and abs(predicted-schedule)<=1200:
                    matches.append((run,i,stop))
        if len(matches)!=1:
            stats['ambiguous' if matches else 'unmatched']+=1;continue
        run,i,stop=matches[0]
        previous=anchors[run['id']].get(i)
        if previous is None or observed>previous['observed']:
            schedule=stop['scheduled_departure'] if row.get('_departure') else stop['scheduled_arrival']
            delta=predicted-schedule
            anchors[run['id']][i]={'delta':delta,'observed':observed,'predicted':stop['scheduled_arrival']+delta,
                'position':bool(row.get('_position')),'departed':bool(row.get('_departure')),
                'number':str(row.get('btrainNo') or '') or None}
    for run in copies:
        values=anchors.get(run['id'])
        if not values: continue
        positions=sorted(values);run['live_anchors']=len(values)
        # 화면에 보일 열차 번호: 가장 최근 실시간 정보의 번호
        run['live_number']=max(values.values(),key=lambda a:a['observed']).get('number')
        stats['matched_trains']+=1;stats['used_anchors']+=len(values)
        previous_departure=None
        for i,stop in enumerate(run['stops']):
            anchor_index=positions[max(0,bisect_right(positions,i)-1)]
            anchor=values[anchor_index]
            arrival=stop['scheduled_arrival']+anchor['delta']
            departure=stop['scheduled_departure']+anchor['delta']
            if previous_departure is not None:
                # Preserve official running durations when inconsistent source
                # anchors would otherwise make the train run backwards in time.
                minimum=max(1,stop['scheduled_arrival']-run['stops'][i-1]['scheduled_departure'])
                arrival=max(arrival,previous_departure+minimum)
            departure=max(departure,arrival+(stop['scheduled_departure']-stop['scheduled_arrival']))
            stop.update(arrival=arrival,departure=departure,
                basis=('live_position' if values[i].get('position') else 'live_eta') if i in values and abs(arrival-values[i]['predicted'])<1 else 'live_projection',
                delay_seconds=round(arrival-stop['scheduled_arrival']),observed_at=datetime.fromtimestamp(anchor['observed'],KST).isoformat())
            previous_departure=departure
    stats['passed_boardings']=close_passed_boardings(copies,index,feed,now_ts,anchors)
    return copies,stats
