"""이전차·다음차: 작은 가짜 시간표로 확인한다."""
import unittest

from test_planner import DAY, IDS, run
from route_shift import shift_route, track_route

RUNS = [run('3', '3001', [('대곡', '07:20'), ('교대', '08:03')]),
        run('3', '3003', [('대곡', '07:26'), ('교대', '08:09')]),
        run('3', '3005', [('대곡', '07:32'), ('교대', '08:15')]),
        run('2', '2201', [('교대', '08:07'), ('역삼', '08:13')]),
        run('2', '2203', [('교대', '08:12'), ('역삼', '08:18')]),
        run('2', '2205', [('교대', '08:19'), ('역삼', '08:25')])]
LEGS = [{'line_id': '3', 'direction': '1', 'origin': IDS['대곡'], 'destination': IDS['교대']},
        {'line_id': '2', 'direction': '1', 'origin': IDS['교대'], 'destination': IDS['역삼']}]


def shift(step, trip_id='3-3003', board='07:26', now='07:24', **changes):
    h, m = map(int, now.split(':'))
    payload = {'legs': LEGS, 'step': step, 'trip_id': trip_id, 'service_date': '2026-11-17',
               'board_at': DAY.replace(hour=int(board[:2]), minute=int(board[3:])).isoformat(),
               'transfer_extra_minutes': 0, 'boarding_seconds': 0,
               'transfer_overrides': {f"{IDS['교대']}:3:2": 120}, **changes}
    return shift_route(payload, DAY.replace(hour=h, minute=m), RUNS, {'available': False})


class RouteShiftTests(unittest.TestCase):
    def numbers(self, result):
        return [leg['train_no'] for leg in result['trip']['legs']]

    def test_previous_and_next_keep_route_and_reconnect_transfer(self):
        self.assertEqual(self.numbers(shift('prev')), ['3001', '2201'])   # 08:03 도착 + 2분 → 08:07
        self.assertEqual(self.numbers(shift('next')), ['3005', '2205'])   # 08:15 도착 + 2분 → 08:19

    def test_previous_train_already_left_is_shown_and_marked(self):
        result = shift('prev', now='07:25')
        self.assertEqual(self.numbers(result), ['3001', '2201'])
        self.assertTrue(result['departed'])
        self.assertFalse(shift('next', now='07:25')['departed'])

    def test_ends_of_list(self):
        self.assertIsNone(shift('prev', trip_id='3-3001', board='07:20')['trip'])
        self.assertIsNone(shift('next', trip_id='3-3005', board='07:32')['trip'])

    def test_unknown_reference_uses_departure_time(self):
        self.assertEqual(self.numbers(shift('prev', trip_id='gone', board='07:30')), ['3003', '2203'])
        self.assertEqual(self.numbers(shift('next', trip_id='gone', board='07:26')), ['3005', '2205'])

    def test_slack_against_deadline(self):
        result = shift('next', deadline=DAY.replace(hour=8, minute=30).isoformat())
        self.assertEqual(result['trip']['slack_minutes'], 5)

    def test_around_returns_neighbours_at_once(self):
        result = shift(None, trip_id='3-3003', board='07:26', around=2)
        self.assertEqual([(t['offset'], self.numbers(t)) for t in result['trips']],
                         [(-1, ['3001', '2201']), (1, ['3005', '2205'])])
        self.assertEqual((result['more_before'], result['more_after']), (False, False))
        options = result['trips'][0]['trip']['transfer_options'][0]['options']
        self.assertEqual([(o['role'], o['trip_id']) for o in options], [('planned', '2-2201'), ('later', '2-2203')])

    def test_invalid_input(self):
        with self.assertRaises(ValueError):
            shift('sideways')
        with self.assertRaises(ValueError):
            shift('prev', legs=[])



def track(second='2-2203', now='07:24', feed=None, picked=False, **changes):
    h, m = map(int, now.split(':'))
    legs = [{**LEGS[0], 'trip_id': '3-3003'}, {**LEGS[1], 'trip_id': second, 'picked': picked}]
    payload = {'legs': legs, 'service_date': '2026-11-17', 'transfer_extra_minutes': 0, 'boarding_seconds': 0,
               'transfer_overrides': {f"{IDS['교대']}:3:2": 120}, **changes}
    return track_route(payload, DAY.replace(hour=h, minute=m), RUNS, feed or {'available': False})


class RouteTrackTests(unittest.TestCase):
    def numbers(self, result):
        return [leg['train_no'] for leg in result['trip']['legs']]

    def options(self, result):
        return [(o['role'], o['trip_id'], o['arrive_at'][11:16], o['tight']) for o in result['transfers'][0]['options']]

    def test_on_time_keeps_trains_and_offers_next(self):
        result = track()
        self.assertEqual(self.numbers(result), ['3003', '2203'])
        self.assertFalse(result['transfers'][0]['missed'])
        self.assertEqual(self.options(result), [('planned', '2-2203', '08:18', False), ('later', '2-2205', '08:25', False)])

    def test_delay_misses_transfer_and_moves_to_next_train(self):
        # 3003이 5분 늦게 달림: 교대 08:14 도착 + 2분 → 08:12 열차를 놓치고 08:19 열차
        current = DAY.replace(hour=7, minute=31)   # 07:26 출발 예정 열차가 07:31에 대곡 출발
        delay = {'line': '3호선', 'train_no': '3003', 'station_name': '대곡', 'direction': '1', 'destination': '교대',
                 'observed_at': current.isoformat(), 'scheduled_at': DAY.replace(hour=7, minute=26).isoformat(),
                 'match_status': 'matched_observation_interval', 'delay_seconds': 300}
        result = track(now='07:31', feed={'available': True, 'source': 'kafka_redis', 'delays': [delay]})
        self.assertEqual(self.numbers(result), ['3003', '2205'])
        self.assertTrue(result['transfers'][0]['missed'])
        self.assertEqual(result['live_legs'], [True, False])
        self.assertEqual(result['trip']['arrive_at'][11:16], '08:25')

    def test_tight_earlier_train_and_picking_it(self):
        # 여유 2분: 08:09 도착 + 걷기 2분 = 08:11, 여유까지 08:13 → 08:12 열차는 '빠듯'
        result = track(transfer_extra_minutes=2)
        self.assertEqual(self.numbers(result), ['3003', '2205'])
        self.assertEqual(self.options(result), [('earlier', '2-2203', '08:18', True), ('planned', '2-2205', '08:25', False)])
        picked = track(transfer_extra_minutes=2, picked=True)
        self.assertEqual(self.numbers(picked), ['3003', '2203'])
        self.assertFalse(picked['transfers'][0]['missed'])

    def test_ran_to_earlier_train_than_walking_allows(self):
        # 교대 08:09 도착, 걷기 2분이면 08:12 열차. 뛰어서 08:10 열차를 탔으면 그것도 고를 수 있다
        runs = RUNS + [run('2', '2202', [('교대', '08:10'), ('역삼', '08:16')])]
        payload = lambda second, picked: {'legs': [{**LEGS[0], 'trip_id': '3-3003'}, {**LEGS[1], 'trip_id': second, 'picked': picked}],
                                          'service_date': '2026-11-17', 'transfer_extra_minutes': 0, 'boarding_seconds': 0,
                                          'transfer_overrides': {f"{IDS['교대']}:3:2": 120}}
        result = track_route(payload('2-2203', False), DAY.replace(hour=7, minute=24), runs, {'available': False})
        self.assertEqual(self.options(result)[0], ('earlier', '2-2202', '08:16', True))   # 08:07 열차는 도착 전이라 안 보임
        picked = track_route(payload('2-2202', True), DAY.replace(hour=7, minute=24), runs, {'available': False})
        self.assertEqual(self.numbers(picked), ['3003', '2202'])
        self.assertEqual(picked['trip']['arrive_at'][11:16], '08:16')
        self.assertEqual(self.options(picked)[0][0], 'planned')

    def test_unknown_first_train(self):
        with self.assertRaises(ValueError):
            track_route({'legs': [{**LEGS[0], 'trip_id': 'gone'}], 'service_date': '2026-11-17'},
                        DAY.replace(hour=7), RUNS, {'available': False})

    def test_pushed_transfer_offers_faster_other_line(self):
        # 3003이 5분 늦어 교대 08:14 도착 → 2호선은 08:40뿐(강남 08:42). 3호선 08:17 → 양재 → 신분당선이 강남 08:36
        runs = [RUNS[1], run('3', '3009', [('교대', '08:17'), ('양재', '08:21')]),
                run('2', '2203', [('교대', '08:12'), ('강남', '08:14')]),
                run('2', '2207', [('교대', '08:40'), ('강남', '08:42')]),
                run('SD', 'D101', [('양재', '08:30'), ('강남', '08:36')])]
        legs = [{**LEGS[0], 'trip_id': '3-3003'}, {**LEGS[1], 'destination': IDS['강남'], 'trip_id': '2-2203'}]
        current = DAY.replace(hour=7, minute=31)
        delay = {'line': '3호선', 'train_no': '3003', 'station_name': '대곡', 'direction': '1', 'destination': '교대',
                 'observed_at': current.isoformat(), 'scheduled_at': DAY.replace(hour=7, minute=26).isoformat(),
                 'match_status': 'matched_observation_interval', 'delay_seconds': 300}
        payload = {'legs': legs, 'service_date': '2026-11-17', 'transfer_extra_minutes': 0, 'boarding_seconds': 0,
                   'transfer_overrides': {f"{IDS['교대']}:3:2": 120}}
        feed = {'available': True, 'source': 'kafka_redis', 'delays': [delay]}
        result = track_route(payload, current, runs, feed)
        self.assertEqual(self.numbers(result), ['3003', '2207'])
        detour = result['detour']
        self.assertEqual((detour['leg_index'], detour['lines'], detour['arrive_at'][11:16]), (1, ['3', 'SD'], '08:36'))
        self.assertEqual(detour['saved_minutes'], 6)
        # 그 길로 바꿔 보내면 그대로 따라가고, 더 빠른 길이 없으니 다시 권하지 않는다
        switched = track_route({**payload, 'legs': [legs[0]] + detour['legs']}, current, runs, feed)
        self.assertEqual(self.numbers(switched), ['3003', '3009', 'D101'])
        self.assertIsNone(switched['detour'])

    def test_on_time_has_no_detour(self):
        self.assertIsNone(track()['detour'])


if __name__ == '__main__':
    unittest.main()
