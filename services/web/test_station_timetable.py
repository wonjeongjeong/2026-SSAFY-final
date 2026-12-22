"""역 시간표: 작은 가짜 시간표로 묶음·시간 범위·종착 제외를 확인한다."""
import copy
import unittest
from unittest import mock

from station_timetable import keep_order, station_timetable
from test_planner import DAY, IDS, run


class StationTimetableTests(unittest.TestCase):
    def test_feed_gap_does_not_resurrect_a_confirmed_passed_train(self):
        now=DAY.replace(hour=7,minute=56)
        train=run('2','2001',[('강남','07:50'),('역삼','07:53'),('선릉','07:56')])
        position={'line':'2호선','trainNo':'2001','statnNm':'역삼','statnTnm':'선릉',
                  'updnLine':'1','trainSttus':'0','recptnDt':now.replace(minute=51).isoformat()}
        feed={'available':False,'known_positions':[position],
              'historical_delays':[{'line':'2호선','station_name':'강남','direction':'1','dow':'TUE',
                                   'hour':'07','minute':'50','samples':4,'delay_seconds':600}]}
        result=station_timetable(IDS['강남'],now=now,runs=[train],feed=feed)
        self.assertEqual(result['groups'],[])
        self.assertGreater(result['live']['passed_boardings'],0)
        # API 3001 is allowed to identify timetable 2001 only with a verified
        # same-run scheduled station/time from the collector's matcher.
        position.update(trainNo='3001',_verified_run={'number':'2001','station':'강남',
            'scheduled_at':DAY.replace(hour=7,minute=50).isoformat(),
            'observed_at':now.replace(minute=51).isoformat()})
        result=station_timetable(IDS['강남'],now=now,runs=[train],feed=feed)
        self.assertEqual(result['groups'],[])
        position['_verified_run']['scheduled_at']=DAY.replace(hour=7,minute=49).isoformat()
        result=station_timetable(IDS['강남'],now=now,runs=[train],feed=feed)
        self.assertEqual(sum(len(g['trains']) for g in result['groups']),1)
        del position['_verified_run']
        # A different train or expired observation cannot close boarding.
        for changes in ({'trainNo':'3001'}, {'trainNo':'2001','recptnDt':now.replace(minute=20).isoformat()}):
            position.update(changes)
            result=station_timetable(IDS['강남'],now=now,runs=[train],feed=feed)
            self.assertEqual(sum(len(g['trains']) for g in result['groups']),1)

    def test_last_verified_delay_is_used_for_fifteen_minutes(self):
        # 선릉에서 2분 늦게 확인된 열차(07:58): 역 사이를 달리는 동안에도 삼성(시간표 08:20)에 2분 늦게 온다고 본다
        train=run('2','2001',[('강남','07:50'),('역삼','07:53'),('선릉','07:56'),('삼성','08:20'),('종합운동장','08:23')])
        seen=DAY.replace(hour=7,minute=58).isoformat()
        position={'line':'2호선','trainNo':'3001','statnNm':'선릉','statnTnm':'종합운동장','updnLine':'1','trainSttus':'1',
                  'recptnDt':seen,'_verified_run':{'number':'2001','station':'선릉',
                  'scheduled_at':DAY.replace(hour=7,minute=56).isoformat(),'observed_at':seen}}
        feed={'available':True,'source':'kafka_redis','delays':[],'positions':[],'known_positions':[position]}
        def samseong(minute):
            result=station_timetable(IDS['삼성'],now=DAY.replace(hour=8,minute=minute),runs=[train],feed=feed)
            return [(t['departure_at'][11:16],t['basis']) for g in result['groups'] for t in g['trains']]
        self.assertEqual(samseong(12),[('08:22','실시간')])   # 확인 14분 뒤: 이어 씀
        result=station_timetable(IDS['삼성'],now=DAY.replace(hour=8,minute=12),runs=[train],feed=feed)
        self.assertEqual(result['groups'][0]['trains'][0]['arrival_at'][11:16],'08:22')   # 'N분 뒤'는 도착 기준
        self.assertEqual(samseong(14),[('08:20','시간표')])   # 16분 뒤: 너무 오래돼 쓰지 않음
        feed['available']=False                               # 실시간이 끊기면 쓰지 않음
        self.assertEqual(samseong(12),[('08:20','시간표')])

    def test_past_train_is_removed_even_if_historical_average_moves_it_into_future(self):
        now=DAY.replace(hour=7,minute=51)
        first=run('2','2001',[('사당','07:35'),('교대','07:45'),('강남','07:50'),('역삼','07:53'),('선릉','07:56')])
        next_train=run('2','2003',[('강남','08:00'),('역삼','08:03'),('선릉','08:06')])
        feed={'available':True,'source':'kafka_redis','positions':[{'line':'2호선','trainNo':'2001',
              'statnNm':'역삼','statnTnm':'선릉','updnLine':'1','trainSttus':'0','recptnDt':now.isoformat()}],
              'historical_delays':[{'line':'2호선','station_name':'강남','direction':'1','dow':'TUE',
                                   'hour':'07','minute':'50','samples':4,'delay_seconds':600}]}
        result=station_timetable(IDS['강남'],now=now,runs=[first,next_train],feed=feed)
        trains=[t for group in result['groups'] for t in group['trains']]
        self.assertEqual([t['train_no'] for t in trains],['2003'])
        self.assertGreater(result['live']['passed_boardings'],0)
        # A departure at this station also closes boarding here.
        feed['positions'][0].update(statnNm='강남',trainSttus='2')
        result=station_timetable(IDS['강남'],now=now,runs=[first,next_train],feed=feed)
        self.assertEqual([t['train_no'] for g in result['groups'] for t in g['trains']],['2003'])

    def test_progress_requires_unique_same_train_and_direction(self):
        now=DAY.replace(hour=7,minute=51)
        first=run('2','2001',[('강남','07:50'),('역삼','07:53'),('선릉','07:56')])
        position={'line':'2호선','trainNo':'2001','statnNm':'역삼','statnTnm':'선릉',
                  'updnLine':'0','trainSttus':'0','recptnDt':now.isoformat()}
        feed={'available':True,'source':'kafka_redis','positions':[position],
              'historical_delays':[{'line':'2호선','station_name':'강남','direction':'1','dow':'TUE',
                                   'hour':'07','minute':'50','samples':4,'delay_seconds':600}]}
        for changed in ({'updnLine':'0'},{'updnLine':'1','trainNo':'3001'}):
            position.update(changed)
            result=station_timetable(IDS['강남'],now=now,runs=[first],feed=feed)
            self.assertEqual(sum(len(g['trains']) for g in result['groups']),1)
        position.update(updnLine='1',trainNo='2001')
        other=copy.deepcopy(first);other['id']+='-other'
        result=station_timetable(IDS['강남'],now=now,runs=[first,other],feed=feed)
        self.assertEqual(result['live']['passed_boardings'],0)

    def setUp(self):
        self.now = DAY.replace(hour=7, minute=30)
        self.runs = [
            run('4', 'A1', [('서울역', '07:35'), ('숙대입구', '07:37'), ('사당', '07:50')]),
            run('4', 'A2', [('서울역', '07:40'), ('숙대입구', '07:42'), ('사당', '07:55')]),
            run('4', 'B1', [('사당', '07:10'), ('숙대입구', '07:30'), ('서울역', '07:33'), ('회현', '07:35')], direction='0'),
            run('4', 'C1', [('사당', '07:15'), ('서울역', '07:45')], direction='0'),           # 서울역 종착: 탈 수 없음
            run('4', 'D1', [('서울역', '09:10'), ('숙대입구', '09:12')]),                      # 1시간 뒤: 제외
            run('GTX-A', 'G1', [('서울역', '07:50'), ('연신내', '07:57')], express=True),
        ]

    def result(self, station='서울역'):
        return station_timetable(IDS[station], now=self.now, runs=self.runs, feed={'available': False})

    def test_groups_by_line_and_next_station_within_one_hour(self):
        r = self.result()
        groups = {(g['line_id'], g['toward']): [t['departure_at'][11:16] for t in g['trains']] for g in r['groups']}
        self.assertEqual(groups, {('4', '숙대입구'): ['07:35', '07:40'], ('4', '회현'): ['07:33'], ('GTX-A', '연신내'): ['07:50']})
        gtx = next(g for g in r['groups'] if g['line_id'] == 'GTX-A')
        self.assertTrue(gtx['trains'][0]['express'])
        self.assertEqual(gtx['trains'][0]['destination'], '연신내')
        self.assertEqual(r['groups'][0]['trains'][0]['basis'], '시간표')

    def test_shows_timetable_time_and_keeps_delayed_train(self):
        # A1(시간표 07:35)이 5분 늦어 07:40 예상: 07:38에 봐도 남고, 큰 시각·순서는 시간표 07:35
        def late(runs, feed, now):
            out = copy.deepcopy(runs)
            for r in out:
                for stop in r['stops']:
                    stop['scheduled_departure'] = stop['departure']
                    if r['number'] == 'A1': stop['departure'] += 300
            return out, {'used_anchors': 1}
        with mock.patch('station_timetable.apply_live', late):
            r = station_timetable(IDS['서울역'], now=DAY.replace(hour=7, minute=38), runs=self.runs, feed={'available': True})
        trains = next(g for g in r['groups'] if g['toward'] == '숙대입구')['trains']
        self.assertEqual([(t['scheduled_at'][11:16], t['departure_at'][11:16], t['delay_minutes']) for t in trains],
                         [('07:35', '07:40', 5), ('07:40', '07:42', 2)])   # 뒤 열차는 앞 열차 2분 뒤로 밀림
        self.assertEqual(trains[1]['basis'], '앞 열차 지연 반영')
        self.assertFalse(any(g['toward'] == '회현' for g in r['groups']))   # 07:33 열차는 이미 떠남

    def test_following_train_never_overtakes(self):
        # 12/22 강남 방면 실제 화면: 17:27 열차 실시간 +14분(17:41), 17:32 열차는 평소 지연 +7분(17:39)으로 앞질러 보였다
        def train(scheduled, arrival, basis, express=False):
            at = lambda hm: f'2026-12-22T{hm}:00+09:00'
            return {'scheduled_at': at(scheduled), 'arrival_at': at(arrival), 'departure_at': at(arrival),
                    'basis_code': basis, 'basis': basis, 'express': express,
                    'delay_minutes': int(arrival[3:]) - int(scheduled[3:])}
        trains = [train('17:27', '17:41', 'live_position'), train('17:32', '17:39', 'historical_projection'),
                  train('17:35', '17:52', 'live_position'), train('17:40', '17:44', 'historical_average')]
        keep_order(trains)
        self.assertEqual([(t['arrival_at'][11:16], t['delay_minutes']) for t in trains],
                         [('17:41', 14), ('17:43', 11), ('17:52', 17), ('17:54', 14)])
        self.assertEqual([t['basis'] for t in trains], ['live_position', '앞 열차 지연 반영', 'live_position', '앞 열차 지연 반영'])
        # 실시간으로 확인한 열차는 앞 열차 추정 때문에 밀지 않는다
        trains = [train('17:27', '17:45', 'historical_average'), train('17:32', '17:40', 'live_eta')]
        keep_order(trains)
        self.assertEqual(trains[1]['arrival_at'][11:16], '17:40')
        # 시간표 간격이 2분보다 짧으면 그 간격만큼만, 급행은 완행과 따로 (앞지를 수 있다)
        trains = [train('17:30', '17:35', 'live_eta'), train('17:31', '17:31', 'timetable'), train('17:32', '17:32', 'timetable', express=True)]
        keep_order(trains)
        self.assertEqual([t['arrival_at'][11:16] for t in trains], ['17:35', '17:36', '17:32'])
        # 이미 충분히 뒤에 오면 그대로
        trains = [train('17:27', '17:30', 'live_eta'), train('17:32', '17:35', 'historical_average')]
        keep_order(trains)
        self.assertEqual((trains[1]['arrival_at'][11:16], trains[1]['basis']), ('17:35', 'historical_average'))

    def test_terminal_and_unknown_station(self):
        self.assertEqual(self.result('사당')['groups'], [])   # 사당 출발 열차는 07:30 전에 떠났다
        with self.assertRaises(ValueError): station_timetable('missing', now=self.now, runs=self.runs, feed={'available': False})


if __name__ == '__main__':
    unittest.main()
