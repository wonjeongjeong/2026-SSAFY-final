"""이전차·다음차: 작은 가짜 시간표로 확인한다."""
import unittest

from test_planner import DAY, IDS, run
from route_shift import shift_route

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

    def test_invalid_input(self):
        with self.assertRaises(ValueError):
            shift('sideways')
        with self.assertRaises(ValueError):
            shift('prev', legs=[])


if __name__ == '__main__':
    unittest.main()
