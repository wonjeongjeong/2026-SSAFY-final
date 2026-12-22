"""Official 19-line drawing topology; actual train services live in timetables.

Display geometry and service patterns are separate. A flattened drawing list
must never connect one branch terminus to the next branch's first station.
"""
from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
from itertools import combinations
import math
from line_catalog import EXTRA_LINES

SOURCE_URL='https://www.seoulmetro.co.kr/kr/getLineData.do'
SOURCE=json.loads(Path(__file__).with_name('metro_source.json').read_text(encoding='utf-8'))
# 노선 표준 색 (서울 지하철 공식 노선 색, 위키백과 Module:Adjacent stations/Seoul Metropolitan Subway 값)
COLORS={'1':'#0052a4','2':'#00a84d','3':'#ef7c1c','4':'#00a4e3',
        '5':'#996cac','6':'#cd7c2f','7':'#747f00','8':'#e6186c'}
SOURCE_KEYS={str(n):f'{n+1}-{n}' for n in range(1,10)}
SOURCE_KEYS.update({identifier:row[0] for identifier,row in EXTRA_LINES.items()})
COLORS['9']='#bdb092'


def text_color(background):
    """노선 배지 글자색: 기본은 흰색(실제 안내판처럼), 노랑·연두처럼 아주 밝은 색만 짙은 남색."""
    channels=[int(background[i:i+2],16)/255 for i in (1,3,5)]
    r,g,b=[c/12.92 if c<=0.03928 else ((c+0.055)/1.055)**2.4 for c in channels]
    return '#19313b' if 0.2126*r+0.7152*g+0.0722*b>0.4 else '#ffffff'
COLORS.update({identifier:row[2] for identifier,row in EXTRA_LINES.items()})


def station_uid(value):
    # The map uses a separate platform ID for the Gyeongui Seoul terminus.
    return 'st'+({'1251':'0150'}.get(value,value))


def point(value):
    x,y=map(float,value.split(','))
    return [round(x*10+80,2),round(y*10+80,2)]


def track_points(rows):
    """역 표시 좌표가 선로에서 옆으로 튀어나온 곳은 바로 앞 선로 점을 역 위치로 쓴다.

    공식 노선도 원본은 일부 역(경춘선 청량리·회기·상봉, 2호선 동대문역사문화공원 등)에
    다른 노선과 같은 '역 표시 좌표'를 넣어 두고, 실제 선로는 앞뒤 점으로 그린다.
    그 좌표를 선에 그대로 이으면 선이 역마다 위아래로 꺾인다.
    판정: 앞 점 P(역 아님)에서 역 S로 가는 방향이 다음 점 N으로 가는 방향과
    직각이거나 반대(내적 ≤ 0)이고 P–S가 30 이하이면, S 대신 P를 쓴다.
    """
    coords=[(r,point(r.get('data-coords') or r['data-moveTo'])) for r in rows if r.get('data-coords') or r.get('data-moveTo')]
    fixed={}
    for i in range(1,len(coords)-1):
        row,here=coords[i];(before,p),(after,n)=coords[i-1],coords[i+1]
        if not row.get('station-nm') or 'data-moveTo' in row or before.get('station-nm') or 'data-moveTo' in before or 'data-moveTo' in after:
            continue
        ps=(here[0]-p[0],here[1]-p[1]);pn=(n[0]-p[0],n[1]-p[1])
        if 0<math.hypot(*ps)<=30 and ps[0]*pn[0]+ps[1]*pn[1]<=0:
            fixed[id(row)]=p
    return fixed


def smooth(points):
    """같은 점 반복과 '갔다가 되돌아오는' 점(예: 수인분당선 왕십리 옆 30px 돌출)을 뺀다."""
    out=[]
    for q in points:
        if out and out[-1]==q:
            continue
        while len(out)>=2:
            a,b=out[-2],out[-1]
            ab=(b[0]-a[0],b[1]-a[1]);bq=(q[0]-b[0],q[1]-b[1])
            if ab[0]*bq[1]-ab[1]*bq[0]==0 and ab[0]*bq[0]+ab[1]*bq[1]<0:
                out.pop()
            else:
                break
        out.append(q)
    return out


def make_network():
    stations={}
    source_lists={}
    by_name={}
    on_track={}
    for key in SOURCE_KEYS.values():
        on_track.update(track_points(SOURCE[key]['stations']))
    def coords(row):
        return on_track.get(id(row)) or point(row['data-coords'])
    for number,key in SOURCE_KEYS.items():
        names=[]
        rows=[r for r in SOURCE[key]['stations'] if r.get('data-coords') or r.get('data-moveTo')]
        position={id(r):i for i,r in enumerate(rows)}
        for row in SOURCE[key]['stations']:
            if not row.get('station-nm'):
                continue
            uid=station_uid(row['data-uid'])
            name=''.join(row['station-nm'].split())
            if name=='총신대입구':
                name='총신대입구(이수)'
            if uid not in stations:
                x,y=coords(row)
                stations[uid]=dict(id=uid,name=name,x=x,y=y,lines=[],
                                   label_position=(row.get('data-labelPos') or '').upper(),aliases=[],points=[])
            station=stations[uid]
            # 환승역은 노선마다 공식 노선도 좌표가 다르다 (예: 상봉 경의중앙선·경춘선 30px).
            # 화면은 이 좌표들을 모두 감싸는 캡슐로 역을 그려 선이 역을 비껴가지 않게 한다.
            here=coords(row)
            i=position.get(id(row),-9)
            # 역 바로 옆(10 이내) 선로 점도 역에 포함 (예: 수인분당선 왕십리 → 옆 선로로 꺾임)
            near=[here]+[point(n['data-coords']) for n in (rows[max(0,i-1):i+2] if i>=0 else [])
                          if n is not row and not n.get('station-nm') and n.get('data-coords')]
            for q in near:
                if math.dist(q,here)<=10 and all(abs(q[0]-o[0])>1 or abs(q[1]-o[1])>1 for o in station['points']):
                    station['points'].append(q)
            if number not in station['lines']:
                station['lines'].append(number)
            if name!=station['name'] and name not in station['aliases']:
                station['aliases'].append(name)
            by_name[name]=uid
            if not names or names[-1]!=uid:
                names.append(uid)
        source_lists[number]=names
    by_name['이수']=by_name['총신대입구(이수)']
    stations[by_name['이수']]['aliases'].extend(['이수','총신대입구'])
    if '불암산' in by_name:
        stations[by_name['불암산']]['aliases'].append('당고개')

    def section(ids,start,end):
        a,b=ids.index(by_name[start]),ids.index(by_name[end])
        return ids[a:b+1] if a<=b else list(reversed(ids[b:a+1]))

    patterns=[]
    def pattern(number,suffix,ids,loop=False,one_way=False):
        patterns.append(dict(id=f'{number}-{suffix}',line_id=number,stations=ids,
                             loop=loop,one_way=one_way))

    one=source_lists['1']
    north=section(one,'연천','구로')
    south=list(dict.fromkeys(uid for uid in section(one,'가산디지털단지','신창') if uid!=by_name['광명']))
    pattern('1','incheon',section(one,'연천','인천'))
    pattern('1','sinchang',north+south)
    pattern('1','gwangmyeong',section(one,'영등포','구로')+section(one,'가산디지털단지','금천구청')+[by_name['광명']])
    pattern('1','seodongtan',north+section(south,'가산디지털단지','병점')+[by_name['서동탄']])
    two=source_lists['2']
    pattern('2','circle',section(two,'신도림','대림'),loop=True)
    pattern('2','sinjeong',section(two,'까치산','신도림'))
    pattern('2','seongsu',[by_name[x] for x in ('성수','용답','신답','용두','신설동')])
    pattern('3','main',list(dict.fromkeys(source_lists['3'])))
    pattern('4','main',list(dict.fromkeys(source_lists['4'])))
    five=source_lists['5']
    pattern('5','hanam',section(five,'방화','하남검단산'))
    pattern('5','macheon',section(five,'방화','강동')+section(five,'둔촌동','마천'))
    six=source_lists['6']
    main6=section(six,'신내','응암')
    # The Eungam loop is one-way: Eungam -> Yeokchon -> ... -> Gusan -> Eungam.
    pattern('6','eungam',main6+section(six,'역촌','구산')+[by_name['응암']]+list(reversed(main6[:-1])),one_way=True)
    pattern('7','main',list(dict.fromkeys(source_lists['7'])))
    pattern('8','main',list(dict.fromkeys(source_lists['8'])))

    edges=[]
    drawings=defaultdict(list)
    for number,key in SOURCE_KEYS.items():
        code_to_uid={r['station-cd']:station_uid(r['data-uid']) for r in SOURCE[key]['stations']
                     if r.get('station-cd') and r.get('data-uid')}
        previous=None
        segment=[]
        drawing=[]
        for row in SOURCE[key]['stations']:
            if 'data-moveTo' in row:
                if len(drawing)>1:
                    drawings[number].append(smooth(drawing))
                drawing=[point(row['data-moveTo'])]
                previous=station_uid(row['data-uid']) if row.get('data-uid') else None
                segment=drawing.copy()
                continue
            if 'data-coords' not in row:
                continue
            coordinate=coords(row)
            drawing.append(coordinate)
            segment.append(coordinate)
            uid=station_uid(row['data-uid']) if row.get('data-uid') else code_to_uid.get(row.get('station-cd'))
            if uid in stations:
                if previous and previous!=uid:
                    edges.append(dict(line_id=number,origin=previous,destination=uid,points=smooth(segment)))
                if previous!=uid:
                    previous=uid
                    segment=[coordinate]
        if len(drawing)>1:
            drawings[number].append(smooth(drawing))
    # Build example service paths from actual adjacent stations. Branches and
    # disconnected GTX-A sections must never become a single flattened ride.
    for number in list(SOURCE_KEYS)[8:]:
        adjacent=defaultdict(set)
        for edge in edges:
            if edge['line_id']==number:
                adjacent[edge['origin']].add(edge['destination'])
                adjacent[edge['destination']].add(edge['origin'])
        terminals=[uid for uid,neighbors in adjacent.items() if len(neighbors)==1]
        for start,end in combinations(terminals,2):
            todo=[(start,[start])]
            while todo:
                current,path=todo.pop()
                if current==end:
                    pattern(number,str(len(patterns)),path)
                    break
                todo.extend((neighbor,path+[neighbor]) for neighbor in adjacent[current] if neighbor not in path)
    for station in stations.values():
        if len(station['lines'])<2:      # 캡슐은 환승역만
            station['points']=[[station['x'],station['y']]]
    # 원본에 이름 위치가 없는 역(경의중앙선 임진강~금촌, 1호선 소요산~덕정 등)은 기본 'E'이면
    # 가로 노선에서 이름이 선 위에 겹친다. 붙은 선 방향으로 정한다: 가로 → 아래(S), 그 밖 → 오른쪽(E).
    for station in stations.values():
        if station['label_position']:
            continue
        here=(station['x'],station['y']);dirs=[]
        for edge in edges:
            if station['id'] in (edge['origin'],edge['destination']) and len(edge['points'])>1:
                pts=edge['points'] if edge['origin']==station['id'] else edge['points'][::-1]
                nxt=next((q for q in pts if math.dist(q,here)>1),None)
                if nxt: dirs.append((nxt[0]-here[0],nxt[1]-here[1]))
        station['label_position']='S' if dirs and all(abs(dx)>abs(dy) for dx,dy in dirs) else 'E'
    def trim(path,number):
        # 종착역 뒤 꼬리(원본 노선도에서 노선 번호 표시가 놓이던 자리)를 자른다. 20 미만 꼬리는 둔다.
        marks=[p for st in stations.values() if number in st['lines'] for p in st['points']]
        on=[i for i,q in enumerate(path) if any(math.dist(q,m)<=1 for m in marks)]
        if not on:
            return path
        first,last=on[0],on[-1]
        if min(math.dist(path[0],m) for m in marks)<20: first=0
        if min(math.dist(path[-1],m) for m in marks)<20: last=len(path)-1
        return path[first:last+1]
    for number in drawings:
        drawings[number]=[t for t in (trim(p,number) for p in drawings[number]) if len(t)>1]
    lines=[]
    for number in COLORS:
        ids=list(dict.fromkeys(source_lists[number]))
        lines.append(dict(id=number,name=f'{number}호선' if number.isdigit() else EXTRA_LINES[number][1],color=COLORS[number],text_color=text_color(COLORS[number]),stations=ids,
                          loop=number=='2',paths=drawings[number],
                          patterns=[p['id'] for p in patterns if p['line_id']==number],station_count=len(ids)))
    return dict(stations=list(stations.values()),lines=lines,patterns=patterns,edges=edges,
                map=dict(width=3100,height=2100),mode='realtime_timetable',scope='수도권 지하철 19개 노선 · 지선 포함',
                source=dict(name='서울교통공사 사이버스테이션',url=SOURCE_URL,checked_date='2026-11-17'),
                assumptions=dict(max_transfers=3),
                notice='지도는 공식 노선 연결입니다. 경로는 실제 시간표와 안전하게 매칭한 실시간 정보로 계산하며, 환승 여유와 혼잡 대기 가정은 별도로 표시합니다.')


from map_layout import tidy


def apply_official_map(network,path=Path(__file__).with_name('metro_map.json')):
    """서울특별시 공식 노선도에서 뽑은 좌표(metro_map.json)로 그림만 바꾼다.

    역 목록·연결·운행 패턴(경로 탐색에 쓰는 정보)은 그대로 두고, 역 위치·이름 위치·선 모양만 덮어쓴다.
    """
    if not path.exists():
        return network
    official=json.loads(path.read_text(encoding='utf-8'))
    # 역 간격·이름 크기·이름 자리 정리 (map_layout.py, 12/22)
    tidy(official,network['stations'])
    for station in network['stations']:
        o=official['stations'].get(station['id'])
        if o:
            station.update(x=o['x'],y=o['y'],points=o['points'],label=o['label'],dots=o.get('dots',[]))
    shapes={}
    for edge in official['edges']:
        shapes[(edge['line_id'],edge['origin'],edge['destination'])]=edge['points']
        shapes[(edge['line_id'],edge['destination'],edge['origin'])]=edge['points'][::-1]
    for edge in network['edges']:
        edge['points']=shapes.get((edge['line_id'],edge['origin'],edge['destination']),edge['points'])
    for line in network['lines']:
        line['paths']=[e['points'] for e in official['edges'] if e['line_id']==line['id']]
    network['map']=dict(width=official['width'],height=official['height'],credit=official['credit'],source=official['source'])
    return network


NETWORK=apply_official_map(make_network())
