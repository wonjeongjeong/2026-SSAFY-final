import unittest

from src.subway_collect.standard_timetable import normalize_train, seconds_of, unpack


class StandardTimetableParsingTests(unittest.TestCase):
    def test_train_numbers_drop_letters_and_leading_zeros(self):
        self.assertEqual([normalize_train(n) for n in ('E9501', 'K2201', '0473', 'B344', '1001')],
                         ['9501', '2201', '473', '344', '1001'])

    def test_packed_stops_both_formats(self):
        self.assertEqual(unpack('001-성수+002-용답'), [('001', '성수'), ('002', '용답')])
        self.assertEqual(unpack('001+06:00+002+06:45'), [('001', '06:00'), ('002', '06:45')])

    def test_times_and_empty_placeholder(self):
        self.assertEqual(seconds_of('05:33'), 5 * 3600 + 33 * 60)
        self.assertEqual(seconds_of(0.25), 6 * 3600)
        self.assertIsNone(seconds_of('00:00'))
        self.assertIsNone(seconds_of(None))


if __name__ == '__main__':
    unittest.main()
