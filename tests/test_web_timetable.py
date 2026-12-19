import unittest
from collections import Counter

from src.subway_collect.web_timetable import (assign_directions, fill_terminals, group_static,
                                              service_seconds, static_rows)


def row(line, train, station, departure, arrival=None, origin='A', destination='D', run_type='일반',
        time_kind=None):
    return {'line': line, 'train_no': train, 'station_name': station, 'arrival_time': arrival,
            'departure_time': departure, 'valid_from': '2026-11-01', 'origin': origin,
            'destination': destination, 'run_type': run_type, 'time_kind': time_kind}


class WebTimetableTest(unittest.TestCase):
    def test_after_midnight_is_same_service_day(self):
        self.assertEqual(service_seconds('00:19:00'), 24 * 3600 + 19 * 60)
        self.assertEqual(service_seconds('05:30:00'), 5 * 3600 + 30 * 60)
        runs = group_static([row('9호선', '1', 'B', '00:05:00'), row('9호선', '1', 'A', '23:55:00')])
        self.assertEqual([s['station'] for s in runs[('9호선', '1')]], ['A', 'B'])

    def test_directions_from_observed_then_segments(self):
        runs = group_static([
            row('L', '1', 'A', '07:00:00'), row('L', '1', 'B', '07:03:00'), row('L', '1', 'C', '07:06:00'),
            row('L', '2', 'C', '07:00:00'), row('L', '2', 'B', '07:03:00'),
            row('L', '3', 'B', '08:00:00'), row('L', '3', 'C', '08:03:00'),      # 기록 없음 → 구간 투표
            row('L', '4', 'X', '08:00:00'), row('L', '4', 'Y', '08:03:00'),      # 아무 근거 없음
            row('L', '5', 'C', '09:00:00'), row('L', '5', 'B', '09:03:00')])     # 반반 → 믿지 않고 구간 투표
        observed = {('L', '1'): Counter({'1': 9, '0': 1}), ('L', '2'): Counter({'0': 4}),
                    ('L', '5'): Counter({'0': 2, '1': 2})}
        got = assign_directions(runs, observed)
        self.assertEqual(got, {('L', '1'): '1', ('L', '2'): '0', ('L', '3'): '1', ('L', '4'): None,
                               ('L', '5'): '0'})
        rows, skipped = static_rows(runs, got)
        self.assertEqual(skipped, 1)
        self.assertNotIn('4', {r[1] for r in rows})

    def test_departure_only_terminal_gets_arrival_from_opposite_direction(self):
        runs = group_static([
            row('GTX-A', 'U1', '운정중앙', '07:00:00', origin='운정중앙', destination='서울역', time_kind='departure'),
            row('GTX-A', 'U1', '연신내', '07:16:00', origin='운정중앙', destination='서울역', time_kind='departure'),
            row('GTX-A', 'U0', '서울역', '07:30:00', origin='서울역', destination='운정중앙', time_kind='departure'),
            row('GTX-A', 'U0', '연신내', '07:36:00', origin='서울역', destination='운정중앙', time_kind='departure')])
        self.assertEqual(fill_terminals(runs), 2)
        last = runs[('GTX-A', 'U1')][-1]            # 연신내 07:16 + (서울역→연신내 6분)
        self.assertEqual((last['station'], last['arrival'], last['departure']), ('서울역', 7 * 3600 + 22 * 60, None))
        last = runs[('GTX-A', 'U0')][-1]            # 연신내 07:36 + (운정중앙→연신내 16분)
        self.assertEqual((last['station'], last['arrival']), ('운정중앙', 7 * 3600 + 52 * 60))
        rows, _ = static_rows(runs, {('GTX-A', 'U1'): '1', ('GTX-A', 'U0'): '0'})
        self.assertIn(['GTX-A', 'U1', '서울역', '1', '07:22:00', None], [r[:6] for r in rows])

    def test_express_and_direct_are_express(self):
        runs = group_static([row('AR', '1', 'A', '07:00:00', run_type='직통'), row('AR', '1', 'B', '07:30:00', run_type='직통')])
        rows, _ = static_rows(runs, {('AR', '1'): '1'})
        self.assertEqual({r[10] for r in rows}, {'급행'})


if __name__ == '__main__':
    unittest.main()
