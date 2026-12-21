"""역 시간표: 작은 가짜 시간표로 묶음·시간 범위·종착 제외를 확인한다."""
import copy
import unittest
from unittest import mock

from station_timetable import station_timetable
from test_planner import DAY, IDS, run


class StationTimetableTests(unittest.TestCase):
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
                         [('07:35', '07:40', 5), ('07:40', '07:40', 0)])
        self.assertFalse(any(g['toward'] == '회현' for g in r['groups']))   # 07:33 열차는 이미 떠남

    def test_terminal_and_unknown_station(self):
        self.assertEqual(self.result('사당')['groups'], [])   # 사당 출발 열차는 07:30 전에 떠났다
        with self.assertRaises(ValueError): station_timetable('missing', now=self.now, runs=self.runs, feed={'available': False})


if __name__ == '__main__':
    unittest.main()
