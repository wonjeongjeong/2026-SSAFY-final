"""Official shortest-transfer walking times plus explicit user margins."""
import csv
from pathlib import Path
import re
from functools import lru_cache

from timetable_data import BY_LINE_NAME,STATIONS,THROUGH,station_id

SOURCE='https://www.data.go.kr/data/15044419/fileData.do'
_table={}
_file=Path(__file__).parent/'import_sources'/'transfer_20260831.csv'
if _file.exists():
    with _file.open(encoding='cp949',newline='') as f:
        for row in csv.DictReader(f):
            a=BY_LINE_NAME.get(row['호선']+'호선');b=BY_LINE_NAME.get(row['환승노선'])
            sid=station_id(a,row['환승역명'])
            value=row['환승소요시간'].strip()
            if a and b and sid and re.fullmatch(r'\d+:\d{2}',value):
                m,s=map(int,value.split(':'));_table[(sid,a,b)]=m*60+s

# 공식 값이 실제보다 짧은 곳: (역, 노선, 노선) → 걷기 초, 양쪽 방향 같음. 공식 값 대신 쓴다.
# 서울역 공항철도 승강장은 아주 깊어 공식 3분 7초(4호선)·4분 18초(1호선)로는 못 간다 (실제 이용, 12/22)
CORRECTIONS={('서울역','4','AR'):480,('서울역','1','AR'):480}
_corrected={}
for (name,a,b),walk in CORRECTIONS.items():
    sid=station_id(a,name)
    if sid: _corrected[(sid,a,b)]=_corrected[(sid,b,a)]=walk


class TransferPolicy:
    def __init__(self,extra_seconds=60,overrides=None,boarding_seconds=30):
        self.extra_seconds=extra_seconds
        self.overrides=overrides or {}
        self.boarding_seconds=boarding_seconds

    @lru_cache(maxsize=4096)
    def get(self,station,from_line,to_line,from_direction='',to_direction=''):
        exact=f'{station}:{from_line}:{to_line}:{from_direction}:{to_direction}'
        pair=f'{station}:{from_line}:{to_line}'
        if (station,from_line,from_direction,to_direction) in THROUGH and from_line==to_line:
            # 같은 열차가 번호만 바꿔 이어 달림 (6호선 응암, 2호선 성수): 내리지 않으니 이동·여유 0
            return {'station':station,'from_line':from_line,'to_line':to_line,
                'from_direction':from_direction,'to_direction':to_direction,
                'walk_seconds':0,'extra_seconds':0,'boarding_seconds':0,'total_seconds':0,
                'basis':'same_train','source':None,'inferred':False}
        if exact in self.overrides or pair in self.overrides:
            walk=self.overrides[exact] if exact in self.overrides else self.overrides[pair]
            basis='user';source=None;inferred=False
        elif (station,from_line,to_line) in _corrected:
            walk=_corrected[(station,from_line,to_line)];basis='field_correction';source=None;inferred=False
        elif (station,from_line,to_line) in _table:
            walk=_table[(station,from_line,to_line)];basis='official_shortest';source=SOURCE;inferred=False
        elif (station,to_line,from_line) in _table:
            walk=_table[(station,to_line,from_line)];basis='official_reverse_assumption';source=SOURCE;inferred=True
        else:
            walk=180 if from_line==to_line else 300
            basis='unverified_assumption';source=None;inferred=True
        return {'station':station,'from_line':from_line,'to_line':to_line,
            'from_direction':from_direction,'to_direction':to_direction,
            'walk_seconds':walk,'extra_seconds':self.extra_seconds,
            'boarding_seconds':self.boarding_seconds,
            'total_seconds':walk+self.extra_seconds+self.boarding_seconds,
            'basis':basis,'source':source,'inferred':inferred}
