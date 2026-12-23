"""Small artificial timetable fixtures test the engine; never served by the app."""
from datetime import datetime,timedelta
import unittest
from unittest import mock

from timetable_data import KST,STATIONS,build_runs
from planner import recommend
from prediction import apply_live
from transfers import TransferPolicy

IDS={s['name']:s['id'] for s in STATIONS.values()}
DAY=datetime(2026,11,17,tzinfo=KST)


def at(value):
    h,m=map(int,value.split(':'))
    return DAY.replace(hour=h,minute=m).timestamp()


def run(line,number,stops,direction='1',express=False):
    return {'id':line+'-'+number,'line':line,'number':number,'direction':direction,
        'destination':stops[-1][0],'origin_name':stops[0][0],'source':'https://example.test/fixture',
        'express':express,'service_date':'2026-11-17',
        'stops':[{'station':IDS[name],'arrival':at(value),'departure':at(value),
            'can_board':i<len(stops)-1,'can_alight':i>0} for i,(name,value) in enumerate(stops)]}


class PlannerTests(unittest.TestCase):
    def test_stream_delay_changes_only_verified_service_occurrence(self):
        current=DAY.replace(hour=7,minute=25)
        runs=[run('GTX-A','X1079',[('대곡','07:24'),('서울역','07:36')])]
        delay={'line':'GTX-A','train_no':'X1079','station_name':'대곡','direction':'1',
            'destination':'서울역','observed_at':current.isoformat(),
            'scheduled_at':DAY.replace(hour=7,minute=24).isoformat(),
            'match_status':'matched_observation_interval','delay_seconds':60}
        feed={'available':True,'source':'kafka_redis','delays':[delay]}
        predicted,stats=apply_live(runs,feed,current)
        self.assertEqual(stats['used_anchors'],1)
        self.assertEqual(predicted[0]['stops'][-1]['arrival'],at('07:37'))
        delay['scheduled_at']=DAY.replace(hour=6,minute=24).isoformat()
        _,stats=apply_live(runs,feed,current)
        self.assertEqual(stats['used_anchors'],0)

    def test_live_train_number_only_for_verified_trains(self):
        # 시간표 X1079 ↔ 실시간 1079: 같은 열차로 확인되면 실시간 번호, 확인 안 된 열차는 번호 없음
        current=DAY.replace(hour=7,minute=25)
        runs=[run('GTX-A','X1079',[('대곡','07:24'),('서울역','07:36')]),
              run('GTX-A','X1081',[('대곡','07:34'),('서울역','07:46')])]
        delay={'line':'GTX-A','train_no':'1079','station_name':'대곡','direction':'1',
            'destination':'서울역','observed_at':current.isoformat(),
            'scheduled_at':DAY.replace(hour=7,minute=24).isoformat(),
            'match_status':'matched_observation_interval','delay_seconds':60}
        predicted,_=apply_live(runs,{'available':True,'source':'kafka_redis','delays':[delay]},current)
        self.assertEqual([r.get('live_number') for r in predicted],['1079',None])

    def setUp(self):
        self.now=DAY.replace(hour=7,minute=15)
        self.payload={'origin':IDS['대곡'],'destination':IDS['역삼'],'deadline':DAY.replace(hour=8,minute=40).isoformat(),
            'transfer_extra_minutes':0,'boarding_seconds':0,'safety_minutes':3,'max_transfers':3,
            'transfer_overrides':{f"{IDS['서울역']}:GTX-A:4":180,f"{IDS['충무로']}:4:3":120,f"{IDS['사당']}:4:2":120,f"{IDS['교대']}:3:2":120}}
        self.runs=[run('GTX-A','X1079',[('대곡','07:24'),('서울역','07:36')]),
            run('4','4001',[('서울역','07:42'),('사당','07:58')]),
            run('4','4003',[('서울역','07:48'),('사당','08:04')]),
            run('2','2101',[('사당','08:03'),('역삼','08:20')]),
            run('2','2103',[('사당','08:10'),('역삼','08:27')]),
            run('3','3001',[('대곡','07:22'),('교대','08:05')]),
            run('2','2201',[('교대','08:09'),('역삼','08:15')])]

    def result(self,feed=None,**changes):
        return recommend({**self.payload,**changes},self.now,self.runs,feed or {'available':False})

    def assert_boardable(self,trip):
        self.assertGreaterEqual(trip['board_ts'],self.now.timestamp())
        for t in trip['transfer_details']:
            self.assertGreaterEqual(t['wait_seconds'],0)
        for leg in trip['legs']:
            self.assertGreater(leg['arrive_ts'],leg['board_ts'])

    def test_routes_are_ranked_by_actual_arrival_not_station_count(self):
        r=self.result()
        self.assertEqual(r['earliest']['route_key'],'3|2')
        self.assertEqual(r['earliest']['arrive_ts'],at('08:15'))
        self.assertIn('GTX-A|4|2',[p['route_key'] for p in r['routes']['fastest']])
        for p in r['routes']['fastest']+r['routes']['latest']: self.assert_boardable(p)

    def test_real_time_delay_changes_which_transfer_train_is_catchable(self):
        # 3호선 경로(08:15)를 빼서 GTX-A 경로가 최적으로 남게 한다. 대안은 최적과 10분 이내만
        # 보여 주므로(Search.ALT_*), 지연 뒤 08:27 GTX-A 경로가 3호선 경로 옆에선 빠진다.
        self.runs=self.runs[:5]
        baseline=self.result()
        feed={'available':True,'arrivals':[{'subwayId':'1032','statnNm':'서울역','btrainNo':'1079','updnLine':'하행','bstatnNm':'서울역','barvlDt':1500,'recptnDt':self.now.isoformat()}]}
        r=self.result(feed)
        before=next(p for p in baseline['routes']['fastest'] if p['route_key']=='GTX-A|4|2')
        after=next(p for p in r['routes']['fastest'] if p['route_key']=='GTX-A|4|2')
        self.assertEqual(before['legs'][1]['train_no'],'4001')
        self.assertEqual(after['legs'][1]['train_no'],'4003')
        self.assertEqual(after['arrive_ts'],at('08:27'))
        self.assertGreater(after['arrive_ts'],before['arrive_ts'])
        self.assertGreater(r['live']['used_anchors'],0)

    def test_latest_departure_is_actual_train_and_meets_deadline(self):
        r=self.result()
        self.assertEqual(r['latest']['board_ts'],at('07:24'))
        self.assertLessEqual(r['latest']['arrive_ts'],at('08:40'))
        self.assert_boardable(r['latest'])

    def test_sending_one_train_uses_next_real_departure(self):
        self.runs=[run('GTX-A','X1',[('대곡','07:24'),('서울역','07:36')]),run('GTX-A','X3',[('대곡','07:44'),('서울역','07:56')])]
        r=self.result(destination=IDS['서울역'],skip_trains=1,max_transfers=0)
        self.assertEqual(r['earliest']['board_ts'],at('07:44'))
        self.assertEqual(r['earliest']['legs'][0]['train_no'],'X3')

    def test_express_does_not_board_at_a_skipped_station(self):
        self.runs=[run('4','E1',[('서울역','07:30'),('사당','07:50')],express=True)]
        r=self.result(origin=IDS['명동'],destination=IDS['사당'])
        self.assertIsNone(r['earliest'])
        self.assertEqual(r['status'],'no_data')

    def test_unreachable_deadline_still_shows_earliest_alternative(self):
        r=self.result(deadline=DAY.replace(hour=8,minute=0).isoformat())
        self.assertEqual(r['status'],'unreachable')
        self.assertIsNone(r['latest'])
        self.assertIsNotNone(r['earliest'])

    def test_fewer_transfers_comes_from_recommended_or_fastest_by_mode(self):
        # 도착 기준: '추천 (N분 여유)' 경로들 중에서, 출발 기준: '가장 빨리 도착' 경로들 중에서 (12/23)
        r=self.result()
        self.assertIn(r['fewer_transfers']['route_key'],[p['route_key'] for p in r['routes']['recommended']])
        self.assertEqual(r['fewer_transfers']['transfers'],min(p['transfers'] for p in r['routes']['recommended']))
        r=self.result(time_mode='depart',depart_at=DAY.replace(hour=7,minute=20).isoformat())
        self.assertIn(r['fewer_transfers']['route_key'],[p['route_key'] for p in r['routes']['fastest']])
        # 목표를 못 맞추면 빠른 경로에서 고른다
        r=self.result(deadline=DAY.replace(hour=8,minute=0).isoformat())
        self.assertIn(r['fewer_transfers']['route_key'],[p['route_key'] for p in r['routes']['fastest']])

    def test_no_timetable_never_fabricates_departures(self):
        self.runs=[]
        r=self.result();self.assertEqual(r['status'],'no_data');self.assertIsNone(r['earliest'])

    def test_deadline_days_ahead_searches_only_near_the_deadline(self):
        # 5일 앞 목표도 추천한다. 탐색은 목표 4시간 전부터라 '지금'과 상관없이 같은 열차를 고른다.
        self.now=DAY-timedelta(days=5)
        r=self.result()
        self.assertEqual(r['status'],'ok')
        self.assertEqual(r['latest']['board_ts'],at('07:24'))
        self.assertEqual(r['earliest']['route_key'],'3|2')
        # 목표 4시간 전보다 이른 열차는 후보가 아니다 (08:40 목표 → 04:40 이후만)
        self.runs=[run('GTX-A','X0',[('대곡','04:00'),('서울역','04:12')])]
        self.assertEqual(self.result(destination=IDS['서울역'],max_transfers=0)['status'],'no_data')

    def test_deadline_beyond_seven_days_is_rejected(self):
        self.now=DAY-timedelta(days=8)
        with self.assertRaises(ValueError): self.result()

    def test_disallow_transfers_and_invalid_input(self):
        self.assertIsNone(self.result(allow_transfer=False)['earliest'])
        for changes in ({'origin':'missing'},{'destination':IDS['대곡']},{'skip_trains':3},{'max_transfers':True},{'allow_transfer':'yes'},{'deadline':'invalid'},{'transfer_overrides':{'bad':5}}):
            with self.subTest(changes=changes),self.assertRaises(ValueError): self.result(**changes)

    def test_depart_mode_finds_earliest_arrival_from_given_time(self):
        # 출발 기준: 그 시각 이후 탈 수 있는 열차로 가장 빨리 도착하는 경로. 목표 도착이 없어 늦은 출발·여유 값은 없다
        r=self.result(time_mode='depart',depart_at=DAY.replace(hour=7,minute=20).isoformat())
        self.assertEqual((r['time_mode'],r['deadline'],r['status']),('depart',None,'ok'))
        self.assertEqual(r['earliest']['route_key'],'3|2')
        self.assertEqual(r['earliest']['arrive_ts'],at('08:15'))
        self.assertIsNone(r['earliest']['slack_minutes'])
        self.assertEqual((r['routes']['latest'],r['latest']),([],None))
        for p in r['routes']['fastest']: self.assert_boardable(p)
        # 07:23 출발이면 07:22 3호선을 못 타서 GTX-A 경로가 가장 빠르다
        r=self.result(time_mode='depart',depart_at=DAY.replace(hour=7,minute=23).isoformat())
        self.assertEqual(r['earliest']['route_key'],'GTX-A|4|2')
        self.assertGreaterEqual(r['earliest']['board_ts'],at('07:23'))

    def test_depart_mode_past_time_is_now_and_invalid_input(self):
        r=self.result(time_mode='depart',depart_at=DAY.replace(hour=6).isoformat())
        self.assertEqual(r['depart_at'],self.now.isoformat())
        for changes in ({'time_mode':'later'},{'time_mode':'depart','depart_at':'invalid'},
                        {'time_mode':'depart','depart_at':(DAY+timedelta(days=8)).isoformat()}):
            with self.subTest(changes=changes),self.assertRaises(ValueError): self.result(**changes)

    def test_weekend_and_holiday_are_rejected_with_reason(self):
        # 웹 시간표는 평일만 있다. 2026-11-17(화) 기준 11-21 토, 11-22 일, 11-23 월
        sat=DAY+timedelta(days=4)
        for changes in ({'deadline':sat.replace(hour=8,minute=40).isoformat()},
                        {'deadline':(DAY+timedelta(days=6)).replace(hour=5,minute=30).isoformat()},   # 월 새벽 = 일요일 운행
                        {'time_mode':'depart','depart_at':(sat+timedelta(days=1)).replace(hour=9).isoformat()}):
            with self.subTest(changes=changes),self.assertRaisesRegex(ValueError,'주말·공휴일'): self.result(**changes)
        # 토 새벽 1시 = 금요일 막차 운행 → 평일로 계산한다
        self.assertIn(self.result(deadline=sat.replace(hour=1).isoformat())['status'],('ok','unreachable','no_data'))
        # 공휴일 지정(config day_type_overrides)도 막는다
        with mock.patch('planner.day_kind',return_value='공휴일'),self.assertRaisesRegex(ValueError,'주말·공휴일'): self.result()

    def test_live_unavailable_note_depends_on_collection_hours(self):
        # 수집 시간 밖(평일 10:00)은 실패가 아니라 언제 반영되는지 안내, 수집 시간(07:15) 안에서만 '조회 실패'
        from planner import COLLECTION_NOTE
        self.now=DAY.replace(hour=10);self.assertIn(COLLECTION_NOTE,self.result(deadline=DAY.replace(hour=12).isoformat())['warnings'])
        self.now=DAY.replace(hour=7,minute=15);w=self.result()['warnings']
        self.assertTrue(any(x.startswith('실시간 조회 실패') for x in w));self.assertNotIn(COLLECTION_NOTE,w)


class PredictionTests(unittest.TestCase):
    def setUp(self):
        self.now=DAY.replace(hour=7,minute=15)
        self.run=run('4','4001',[('서울역','07:16'),('사당','07:32')])
        self.row={'subwayId':'1004','statnNm':'서울역','btrainNo':'4001','updnLine':'하행','bstatnNm':'사당','barvlDt':90,'recptnDt':DAY.replace(hour=7,minute=14,second=30).isoformat()}

    def predict(self,row=None,runs=None):
        return apply_live(runs or [self.run],{'available':True,'arrivals':[row or self.row]},self.now)

    def test_eta_is_relative_to_source_generation_not_request_time(self):
        runs,stats=self.predict()
        self.assertEqual(runs[0]['stops'][0]['arrival'],at('07:16'))
        self.assertEqual(runs[0]['stops'][1]['delay_seconds'],0)
        self.assertEqual(stats['used_anchors'],1)

    def test_stale_unknown_zero_and_ambiguous_values_do_not_update(self):
        for row in ({**self.row,'recptnDt':DAY.replace(hour=7).isoformat()},
                    {**self.row,'barvlDt':0},{**self.row,'bstatnNm':'오이도'},{**self.row,'btrainNo':'9999'}):
            with self.subTest(row=row): self.assertEqual(self.predict(row)[1]['used_anchors'],0)
        duplicate={**self.run,'id':'another-occurrence'}
        self.assertEqual(self.predict(runs=[self.run,duplicate])[1]['ambiguous'],1)

    def test_delay_is_not_added_again_at_every_station(self):
        row={**self.row,'barvlDt':210}
        runs,stats=self.predict(row)
        self.assertEqual([s['delay_seconds'] for s in runs[0]['stops']],[120,120])

    def test_live_gtx_departure_projects_from_observed_status(self):
        raw=run('GTX-A','X1079',[('대곡','07:14'),('서울역','07:26')])
        feed={'available':True,'arrivals':[],'positions':[{'line':'GTX-A','trainNo':'1079','trainSttus':'2','updnLine':'1','statnTnm':'서울역','statnNm':'대곡','recptnDt':self.now.isoformat()}]}
        result,stats=apply_live([raw],feed,self.now)
        self.assertEqual(result[0]['stops'][1]['arrival'],at('07:27'))
        self.assertEqual(stats['used_anchors'],1)


class TransferAndImportTests(unittest.TestCase):
    def test_direct_reverse_and_user_override_are_distinguished(self):
        p=TransferPolicy(120,{},30)
        direct=p.get(IDS['서울역'],'4','GTX-A')
        reverse=p.get(IDS['서울역'],'GTX-A','4')
        self.assertEqual(direct['walk_seconds'],220)
        self.assertFalse(direct['inferred']);self.assertTrue(reverse['inferred'])
        custom=TransferPolicy(0,{f"{IDS['서울역']}:GTX-A:4":600},30)
        self.assertEqual(custom.get(IDS['서울역'],'GTX-A','4')['total_seconds'],630)
        self.assertEqual(custom.get(IDS['서울역'],'4','GTX-A')['walk_seconds'],220)

    def test_expired_schedule_is_excluded_and_24h_is_next_day(self):
        base={'line':'4','number':'1','direction':'1','branch':None,'origin':'서울역','destination':'사당','express':'N','valid_from':'2026-01-01','valid_until':None,'temporary':'N','day_type':'평일','source':'test'}
        rows=[{**base,'station':'서울역','arrival':None,'departure':'24:10:00'}, {**base,'station':'사당','arrival':'24:30:00','departure':None},
              {**base,'number':'expired','station':'서울역','arrival':None,'departure':'07:10:00','valid_until':'2026-11-16'},
              {**base,'number':'expired','station':'사당','arrival':'07:30:00','departure':None,'valid_until':'2026-11-16'}]
        runs,_=build_runs(rows,DAY.date())
        self.assertEqual(len(runs),1)
        self.assertEqual(datetime.fromtimestamp(runs[0]['stops'][0]['departure'],KST).date(),DAY.date()+timedelta(days=1))
        self.assertFalse(runs[0]['stops'][-1]['can_board'])

    def test_real_loop_does_not_split_at_repeated_non_origin_station(self):
        names=['신내','응암','역촌','불광','독바위','연신내','구산','응암','새절']
        rows=[]
        for i,name in enumerate(names):
            rows.append({'line':'6','number':'6101','direction':'0','branch':None,'origin':'신내','destination':'새절','express':'N','valid_from':None,'valid_until':None,'temporary':'N','day_type':'평일','source':'test','station':name,'arrival':f'07:{i*3:02}:00','departure':f'07:{i*3:02}:20' if i<len(names)-1 else None})
        runs,_=build_runs(rows,DAY.date())
        self.assertEqual(len(runs),1)
        self.assertEqual([s['station'] for s in runs[0]['stops']].count(IDS['응암']),2)


class EungamLoopTests(unittest.TestCase):
    """6호선 응암 순환: 출발역 응암을 한 바퀴 돌아 다시 지나도 같은 운행이다 (12/22, 불광→새절이 막혔던 문제)."""
    def rows(self,number,start,names):
        out=[]
        for i,name in enumerate(names):
            arrival=None if i==0 else f'{start:02}:{i*2:02}:00'
            departure=None if i==len(names)-1 else f'{start:02}:{i*2:02}:30'
            out.append({'line':'6','number':number,'direction':'1','branch':None,'origin':'응암','destination':'신내','express':'N',
                'valid_from':None,'valid_until':None,'temporary':'N','day_type':'평일','source':'test','station':name,'arrival':arrival,'departure':departure})
        return out

    def test_origin_revisit_with_arrival_keeps_one_run(self):
        names=['응암','역촌','불광','독바위','연신내','구산','응암','새절','증산']
        runs,_=build_runs(self.rows('6001',5,names),DAY.date())
        self.assertEqual(len(runs),1)
        stations=[s['station'] for s in runs[0]['stops']]
        self.assertEqual(stations.count(IDS['응암']),2)
        self.assertLess(stations.index(IDS['불광']),stations.index(IDS['새절']))

    def test_reused_number_still_splits_at_new_departure(self):
        rows=self.rows('6001',5,['응암','새절','증산'])+self.rows('6001',7,['응암','새절','증산'])
        runs,_=build_runs(rows,DAY.date())
        self.assertEqual(len(runs),2)


class ThroughTrainTests(unittest.TestCase):
    """시간표에선 끝나지만 같은 열차가 번호만 바꿔 이어 달리는 곳 (6호선 응암, 2호선 성수, 12/22)."""
    def pairs(self,turn_back=False):
        runs=[]
        for h in range(6,16):
            runs.append(run('6',f'60{h:02}',[('새절',f'{h:02}:00'),('응암',f'{h:02}:02')],direction='0'))
            runs.append(run('6',f'61{h:02}',[('응암',f'{h:02}:02'),('새절' if turn_back else '역촌',f'{h:02}:04')]))
        return runs

    def test_continuing_runs_are_found(self):
        from timetable_data import through_points
        self.assertEqual(through_points(self.pairs()),{(IDS['응암'],'6','0','1')})

    def test_turning_back_is_a_real_change(self):
        from timetable_data import through_points
        self.assertEqual(through_points(self.pairs(turn_back=True)),set())

    def test_staying_on_board_needs_no_transfer_time(self):
        import timetable_data
        key=(IDS['응암'],'6','0','1')
        with mock.patch.object(timetable_data,'THROUGH',{key}), mock.patch('transfers.THROUGH',{key}):
            t=TransferPolicy(120,{},30).get(IDS['응암'],'6','6','0','1')
        self.assertEqual((t['total_seconds'],t['basis']),(0,'same_train'))


class NoRideBackTests(unittest.TestCase):
    """같은 열차를 더 일찍 탈(내릴) 수 있으면 지나쳤다 되돌아오지 않는다 (12/22, 명일→지평이 공덕까지 갔다 왕십리로 돌아옴)."""
    def setUp(self):
        from raptor import RaptorSearch
        self.runs=[run('5','5001',[('명일','07:00'),('왕십리','07:20'),('공덕','07:35')]),
            run('GJ','G001',[('공덕','07:50'),('왕십리','08:10'),('지평','09:30')])]
        self.search=RaptorSearch(self.runs,TransferPolicy(0,{},0),at('06:55'),at('10:00'),max_transfers=4)

    def route(self,backwards):
        legs=self.search._journeys(IDS['명일'],IDS['지평'],backwards,0,None,None)[-1]
        return [(l['line_id'],STATIONS[l['origin']]['name'],STATIONS[l['destination']]['name']) for l in legs]

    def test_forward_boards_where_the_train_is_first_reachable(self):
        self.assertEqual(self.route(False),[('5','명일','왕십리'),('GJ','왕십리','지평')])

    def test_backward_alights_at_the_first_useful_stop(self):
        self.assertEqual(self.route(True),[('5','명일','왕십리'),('GJ','왕십리','지평')])


if __name__=='__main__': unittest.main()
