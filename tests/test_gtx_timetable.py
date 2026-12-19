
"""GTX-A 시간표: 적재 때 편으로 묶기 + 출발역 기준 짝짓기로 지연 계산."""
from datetime import timedelta
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.test_collection import Fixture, TUESDAY
from src.subway_collect import gtx_timetable
from src.subway_collect.derive import match_delays, save_positions

ROOT = Path(__file__).resolve().parents[1]
REAL_FILE = ROOT / 'data' / 'GTX-A_시간표.xlsx'


def row(order, station, direction, terminal, minutes, segment='운정중앙-서울역'):
    return dict(segment=segment, order=order, code=f'X{order}', station=station, direction=direction,
                terminal=terminal, minutes=minutes)


# 18:00 / 18:10 운정중앙 출발 서울역행 2편 (분 단위, 운행일 기준)
SAMPLE = [row(1, '운정중앙', '하행', '서울역', m) for m in (1080, 1090)] + \
         [row(2, '킨텍스', '하행', '서울역', m) for m in (1084, 1094)] + \
         [row(3, '대곡', '하행', '서울역', m) for m in (1089, 1099)] + \
         [row(3, '대곡', '상행', '운정중앙', m) for m in (1081, 1091)] + \
         [row(2, '킨텍스', '상행', '운정중앙', m) for m in (1086, 1096)]


class BuildTripsTests(unittest.TestCase):
    def test_kth_departures_become_one_trip_in_route_order(self):
        trips = gtx_timetable.build_trips(SAMPLE)
        down = [t for t in trips if t['direction'] == '하행']
        up = [t for t in trips if t['direction'] == '상행']
        self.assertEqual(down[1]['stops'], [('운정중앙', 1090), ('킨텍스', 1094), ('대곡', 1099)])
        self.assertEqual((down[0]['origin'], down[0]['terminal']), ('운정중앙', '서울역'))
        self.assertEqual(up[0]['stops'], [('대곡', 1081), ('킨텍스', 1086)])   # 상행은 역순서가 작아지는 쪽
        self.assertEqual(up[0]['origin'], '대곡')

    def test_unequal_counts_or_overtaking_stop_loading(self):
        with self.assertRaises(ValueError):
            gtx_timetable.build_trips(SAMPLE + [row(2, '킨텍스', '하행', '서울역', 1100)])
        broken = [r if not (r['station'] == '킨텍스' and r['direction'] == '하행' and r['minutes'] == 1084)
                  else {**r, 'minutes': 1079} for r in SAMPLE]
        with self.assertRaises(ValueError):
            gtx_timetable.build_trips(broken)

    @unittest.skipUnless(REAL_FILE.exists(), 'data/GTX-A_시간표.xlsx 없음')
    def test_real_file_has_equal_counts_on_every_station(self):
        trips = gtx_timetable.build_trips(gtx_timetable.read_rows(REAL_FILE))
        counts = {}
        for trip in trips:
            counts[(trip['segment'], trip['direction'])] = counts.get((trip['segment'], trip['direction']), 0) + 1
        self.assertEqual(counts, {('운정중앙-서울역', '하행'): 141, ('운정중앙-서울역', '상행'): 141,
                                  ('수서-동탄', '하행'): 60, ('수서-동탄', '상행'): 60})


class GtxMatchingTests(Fixture):
    def load(self):
        path = self.root / 'gtx.xlsx'
        path.write_bytes(b'sample')
        with patch.object(gtx_timetable, 'read_rows', return_value=SAMPLE):
            return gtx_timetable.load_gtx_timetable(self.store, path)

    def position(self, seconds, station, status, train='1010', terminal='서울역', direction='1'):
        observed = TUESDAY + timedelta(seconds=seconds)
        data = dict(trainNo=train, statnId='1032000' + str(len(station)), statnNm=station, updnLine=direction,
                    trainSttus=status, statnTnm=terminal, directAt='0', recptnDt=observed.strftime('%Y-%m-%d %H:%M:%S'))
        save_positions(self.store, self.config, [data], observed + timedelta(seconds=5), 'GTX-A')

    def test_loaded_rows_carry_trip_number_origin_and_terminal(self):
        result = self.load()
        self.assertEqual(result['inserted'], 10)
        rows = self.store.db.execute("SELECT train_no, station_name, arrival_time, valid_from, day_type, "
                                     "payload_json->>'dptreStnNm' o, payload_json->>'arvlStnNm' d "
                                     "FROM static_timetable WHERE line='GTX-A' ORDER BY train_no, arrival_time").fetchall()
        self.assertEqual(tuple(rows[0]), ('GTXA-U0-001', '대곡', '18:01:00', '2026-11-01', '평일', '대곡', '운정중앙'))
        self.assertIn(('GTXA-U1-002', '킨텍스', '18:14:00'), [tuple(r)[:3] for r in rows])
        self.assertEqual(self.load()['inserted'], 0)   # 같은 파일을 다시 넣어도 그대로

    def test_origin_pairing_gives_gtx_delays(self):
        self.load()
        self.position(-300, '대곡', '1', train='1001', terminal='운정중앙', direction='0')  # 수집 시간대 시작
        self.position(0, '운정중앙', '1')          # 출발역 (지연 제외)
        self.position(40, '운정중앙', '2')
        self.position(270, '킨텍스', '1')           # 18:04:30, 1편 18:04 → +30초
        self.position(300, '킨텍스', '2')
        self.position(600, '대곡', '1')             # 18:10:00, 1편 18:09 → +60초
        match_delays(self.store, '2026-11-10', self.config)
        rows = {r['station_name']: r for r in self.store.db.execute(
            "SELECT * FROM delays WHERE line='GTX-A' AND train_no='1010'").fetchall()}
        self.assertEqual(rows['킨텍스']['delay_seconds'], 30)
        self.assertEqual(rows['대곡']['delay_seconds'], 60)
        self.assertEqual(rows['대곡']['match_method'], 'origin_pairing')
        self.assertNotEqual(rows['운정중앙']['match_status'], 'matched_observation_interval')


if __name__ == '__main__':
    unittest.main()
