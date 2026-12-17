"""Offline tests; fixtures are synthetic and never written to production data/."""
from datetime import datetime, timedelta
import gzip
import io
import json
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError, URLError

from src.subway_collect.config import Config, DAYS, KST, ROOT, load_keys
from src.subway_collect.derive import save_arrival_samples, save_positions, match_delays, schedule_at
from src.subway_collect.http import Client, SourceError
from src.subway_collect.providers import arrival_response, position_response, public_response, seoul_open_response, public_url
from src.subway_collect.runner import Runner
from src.subway_collect.storage import Store, dumps
from src.subway_collect.standard_timetable import normalize_train

TUESDAY = datetime(2026, 11, 10, 18, 0, tzinfo=KST)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        values = json.loads((ROOT / 'config/collector.json').read_text(encoding='utf8'))
        self.config = Config(self.root, values)
        self.store = Store(self.root)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def row(self, seconds=0, status='0', **extra):
        return dict(trainNo='2001', statnId='1002000222', statnNm='강남', updnLine='1',
                    trainSttus=status, recptnDt=(TUESDAY+timedelta(seconds=seconds)).strftime('%Y-%m-%d %H:%M:%S'), **extra)

    def save(self, seconds, status='0'):
        row = self.row(seconds, status)
        return save_positions(self.store, self.config, [row], TUESDAY+timedelta(seconds=seconds+1), '2호선')


class WindowsTests(Fixture):
    def test_boundaries_all_days_and_next_day(self):
        for day in range(7):
            d = TUESDAY+timedelta(days=day)
            for hour, minute, expected in [(6,29,False),(6,30,True),(9,29,True),(9,30,False),(17,30,True),(20,29,True),(20,30,False)]:
                self.assertEqual(self.config.active(d.replace(hour=hour,minute=minute)), expected and d.weekday() in self.config.values['weekdays'])
        late = TUESDAY.replace(hour=21)
        self.assertEqual(self.config.next_start(late), TUESDAY.replace(day=11,hour=6,minute=30))

    def test_invalid_and_overlapping_windows(self):
        self.config.values['windows'] = [['06:30','09:30'],['09:00','10:00']]
        with self.assertRaises(ValueError):
            self.config.validate()

    def test_keys_reload_without_printing_secret(self):
        (self.root / '.env').write_text('SEOUL_SUBWAY_API_KEY="abc123"\n', encoding='utf8')
        self.assertEqual(load_keys(self.root)['SEOUL_SUBWAY_API_KEY'], 'abc123')
        (self.root / '.env').write_text('SEOUL_SUBWAY_API_KEY=new\n', encoding='utf8')
        self.assertEqual(load_keys(self.root)['SEOUL_SUBWAY_API_KEY'], 'new')


class ParserTests(unittest.TestCase):
    def test_position_pagination_total_and_empty(self):
        rows,total = position_response({'errorMessage':{'code':'INFO-000','total':1200},'realtimePositionList':[{'trainNo':'1','statnId':'2'}]})
        self.assertEqual((len(rows),total),(1,1200))
        self.assertEqual(position_response({'code':'INFO-200'}),([],0))

    def test_api_errors_are_not_empty_success(self):
        for parser, doc in [(position_response,{'errorMessage':{'code':'ERROR-337'}}),
                            (public_response,{'header':{'resultCode':'30'}})]:
            with self.assertRaises(SourceError):
                parser(doc)

    def test_public_singleton_and_empty(self):
        self.assertEqual(public_response({'response':{'header':{'resultCode':'00'},'body':{'totalCount':1,'items':{'item':{'a':1}}}}}),([{'a':1}],1))
        self.assertEqual(public_response({'header':{'resultCode':0},'body':{'totalCount':0,'items':''}}),([],0))

    def test_encoded_service_key_is_encoded_once(self):
        url = public_url('schedule','getTrainSch','abc%2Bdef%3D',{})
        self.assertIn('abc%2Bdef%3D',url)
        self.assertNotIn('%252B',url)



class DerivationTests(Fixture):
    def test_dedup_restart_and_arrival_interval(self):
        self.save(0,'0')
        self.store.close()
        self.store = Store(self.root)
        self.assertEqual(self.save(0,'0'),0)
        self.save(30,'1')
        self.save(60,'1')
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM arrivals').fetchone()[0],1)
        row = self.store.db.execute('SELECT * FROM arrivals').fetchone()
        self.assertEqual(row['quality'],'event_observation')

    def test_first_seen_arrival_not_used_as_precise_label(self):
        self.save(0,'1')
        match_delays(self.store,'2026-11-10')
        row = self.store.db.execute('SELECT * FROM delays').fetchone()
        self.assertEqual(row['match_status'],'first_seen')
        self.assertIsNone(row['delay_seconds'])

    def timetable(self, station='강남', arrival='18:00:00', origin='시청', destination=None):
        with self.store.db:
            self.store.insert('timetable',dict(event_id='tt-'+station,fetched_date='2026-11-10',line='2호선',
                train_no='2001',station_name=station,direction='1',day_type='평일',arrival_time=arrival,
                payload_json=dumps({'dptreStnNm':origin,'arvlStnNm':destination})))

    def seen(self, seconds, status, station):
        row = dict(self.row(seconds,status), statnNm=station, statnId='id-'+station)
        save_positions(self.store,self.config,[row],TUESDAY+timedelta(seconds=seconds+1),'2호선')

    def delay(self):
        match_delays(self.store,'2026-11-10')
        return tuple(self.store.db.execute('SELECT d.match_status, d.delay_seconds, a.quality '
            'FROM delays d JOIN arrivals a ON a.event_id=d.arrival_id ORDER BY a.observed_at DESC').fetchone())

    def test_skipped_intermediate_events_use_arrival_event_time(self):
        # API가 역삼 출발·강남 진입 이벤트를 빠뜨려 직전 관측이 150초 전 역삼 도착인 경우 (12/14 버려진 도착의 58%)
        self.seen(0,'1','역삼')
        self.seen(150,'1','강남')
        self.timetable(arrival='18:02:00')
        self.assertEqual(self.delay(), ('matched_observation_interval', 30.0, 'event_observation'))

    def test_train_from_earlier_collection_window_is_first_seen(self):
        self.seen(0,'1','역삼')
        self.seen(4*3600+1,'1','강남')
        self.timetable(arrival='22:00:00')
        self.assertEqual(self.delay()[0], 'first_seen')

    def test_long_gap_inside_window_still_counts(self):
        # 공항철도 직통: 서울역 출발 후 45분 동안 중간역 기록이 없다
        self.seen(0,'2','역삼')
        self.seen(2700,'1','강남')
        self.timetable(arrival='18:44:00')
        self.assertEqual(self.delay()[:2], ('matched_observation_interval', 60.0))

    # 종착역 매칭(terminal_match)은 출발역 기준 짝짓기 노선(9호선·신분당선·공항철도)이 아닌 표준데이터 노선에 쓴다.
    def standard_timetable(self, train='E2001', destination='성수', origin='시청', arrival='18:02:00'):
        with self.store.db:
            self.store.insert('static_timetable',dict(event_id='std-'+train+destination,source='표준',source_sha256='x',
                valid_from='2026-06-01',day_type='평일',line='우이신설선',train_no=normalize_train(train),station_name='강남',
                direction='*',arrival_time=arrival,payload_json=dumps({'dptreStnNm':origin,'arvlStnNm':destination}),
                loaded_at='2026-12-15T00:00:00+09:00'))

    def seen9(self, seconds, status, station, **extra):
        row = dict(self.row(seconds,status), statnNm=station, statnId='id-'+station, statnTnm='성수', **extra)
        save_positions(self.store,self.config,[row],TUESDAY+timedelta(seconds=seconds+1),'우이신설선')

    def test_standard_timetable_matches_by_number_and_terminal_without_direction(self):
        self.seen9(0,'1','역삼')
        self.seen9(150,'1','강남')           # 위치 열차번호 '2001' ↔ 시간표 'E2001', 종착역 성수 일치
        self.standard_timetable()
        self.assertEqual(self.delay()[:2], ('matched_observation_interval', 30.0))

    def test_standard_timetable_refuses_other_terminal(self):
        self.seen9(0,'1','역삼')
        self.seen9(150,'1','강남')
        self.standard_timetable(destination='김포공항')   # 같은 번호라도 종착역이 다르면 다른 열차
        self.assertNotEqual(self.delay()[0], 'matched_observation_interval')

    def test_realtime_station_names_resolve_to_standard_timetable_names(self):
        from src.subway_collect.derive import canonical_station, station_resolver
        rows = [{'line': '우이신설선', 'station_name': '4.19민주묘지'}, {'line': '경강선', 'station_name': '세종대왕릉'}]
        resolve = station_resolver(self.store, '2026-11-10', rows)
        self.assertEqual(resolve('우이신설선', '4.19 민주묘지'), '4.19민주묘지')
        self.assertEqual(resolve('경강선', '세종왕릉'), '세종대왕릉')
        self.assertEqual(canonical_station('경강선', '세종왕릉'), '세종대왕릉')
        self.assertEqual(resolve('2호선', '세종왕릉'), '세종왕릉')   # 다른 노선에는 적용하지 않는다

    def test_old_left_censored_rows_are_reclassified(self):
        from src.subway_collect.derive import reclassify_arrivals
        self.seen(0,'1','역삼')
        self.seen(150,'1','강남')
        self.timetable(arrival='18:02:00')
        with self.store.db:
            self.store.db.execute("UPDATE arrivals SET quality='left_censored'")
        self.assertEqual(reclassify_arrivals(self.store,'2026-11-10',self.config), {'first_seen':1,'event_observation':1})
        self.assertEqual(self.delay(), ('matched_observation_interval', 30.0, 'event_observation'))

    def test_origin_station_arrival_excluded_but_terminal_kept(self):
        self.seen(0,'2','충정로')
        self.seen(60,'1','시청')
        self.timetable(station='시청', arrival='18:01:00', origin='시청')
        self.assertEqual(self.delay()[0], 'origin_station')
        self.seen(120,'2','시청')
        self.seen(240,'1','을지로입구')
        self.timetable(station='을지로입구', arrival='18:03:00', origin='시청', destination='을지로입구')
        self.assertEqual(self.delay()[:2], ('matched_observation_interval', 60.0))

    def test_stale_and_out_of_order_do_not_create_false_arrivals(self):
        self.save(60,'0')
        save_positions(self.store,self.config,[self.row(30,'1')],TUESDAY+timedelta(seconds=61),'2호선')
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM arrivals').fetchone()[0],0)

    def test_late_received_arrival_still_counts(self):
        # '도착' 기록을 3분 늦게 받아도 기록 시각은 정확하다. 지도에는 안 보이지만(stale) 지연 계산에는 쓴다.
        self.save(0,'0')
        save_positions(self.store,self.config,[self.row(90,'1')],TUESDAY+timedelta(seconds=270),'2호선')
        row = self.store.db.execute('SELECT a.quality, a.observed_at, p.quality FROM arrivals a '
                                    'JOIN positions p ON p.event_id=a.position_event_id').fetchone()
        self.assertEqual(tuple(row), ('event_observation', (TUESDAY+timedelta(seconds=90)).isoformat(), 'ok'))

    def test_matched_delay_keeps_sampling_interval_and_negative_values(self):
        self.save(0,'0')
        self.save(30,'1')
        with self.store.db:
            self.store.insert('timetable',dict(event_id='tt',fetched_date='2026-11-10',line='2호선',
                train_no='2001',station_name='강남',direction='1',day_type='평일',arrival_time='18:00:40',payload_json='{}'))
        match_delays(self.store,'2026-11-10')
        row = self.store.db.execute('SELECT * FROM delays').fetchone()
        self.assertEqual(row['delay_seconds'],-10)
        self.assertEqual(row['match_status'],'matched_observation_interval')

    def test_ambiguous_schedule_not_guessed(self):
        self.save(0,'0'); self.save(30,'1')
        with self.store.db:
            for eid in ('one','two'):
                self.store.insert('timetable',dict(event_id=eid,fetched_date='2026-11-10',line='2호선',
                    train_no='2001',station_name='강남',direction='1',arrival_time='18:00:00',payload_json='{}'))
        match_delays(self.store,'2026-11-10')
        self.assertEqual(self.store.db.execute('SELECT match_status FROM delays').fetchone()[0],'ambiguous_timetable')

    def test_over_midnight_timetable(self):
        self.assertEqual(schedule_at('2026-11-10','25:10:00'),datetime(2026,11,11,1,10,tzinfo=KST))
        self.assertIsNone(schedule_at('2026-11-10','99:88:00'))


class OriginPairingTests(Fixture):
    """신분당선·9호선·공항철도: 실시간 번호 대신 출발역을 떠난 뒤 처음 도착한 역의 시각으로 시간표 운행과 짝짓는다."""

    def setUp(self):
        super().setUp()
        # 이 수집 시간대의 첫 수집은 10분 전(17:50). 아래 열차들은 수집 도중에 운행을 시작한 것이 된다.
        self.seen('2호선', '0000', -600, '0', '시청', '성수')

    def trip(self, line, raw, stops, kind='일반'):
        with self.store.db:
            for order, (station, clock) in enumerate(stops):
                self.store.insert('static_timetable', dict(
                    event_id=f'trip-{line}-{raw}-{order}', source='표준', source_sha256='x', valid_from='2026-06-01',
                    day_type='평일', line=line, train_no=normalize_train(raw), station_name=station, direction='*',
                    arrival_time=clock, loaded_at='2026-12-15T00:00:00+09:00',
                    payload_json=dumps({'trainNoRaw': raw, 'runType': kind, 'dptreStnNm': stops[0][0],
                                        'arvlStnNm': stops[-1][0], 'order': order})))

    def seen(self, line, train, seconds, status, station, destination, express='0'):
        row = dict(trainNo=train, statnId='id-'+station, statnNm=station, updnLine='0', trainSttus=status,
                   statnTnm=destination, directAt=express,
                   recptnDt=(TUESDAY+timedelta(seconds=seconds)).strftime('%Y-%m-%d %H:%M:%S'))
        save_positions(self.store, self.config, [row], TUESDAY+timedelta(seconds=seconds+1), line)

    def delays(self):
        match_delays(self.store, '2026-11-10')
        return [tuple(r) for r in self.store.db.execute(
            'SELECT d.station_name, d.match_status, d.delay_seconds, d.match_method FROM delays d '
            'JOIN arrivals a ON a.event_id=d.arrival_id ORDER BY a.observed_at')]

    def test_shinbundang_pairs_by_origin_departure_despite_different_number(self):
        # 실시간 번호 '1'은 시간표 'B010'과 번호가 다르다. 18:00 광교 출발 운행과 짝지어야 한다.
        self.trip('신분당선', 'B010', [('광교', '18:00:00'), ('광교중앙', '18:03:00'), ('상현', '18:06:00'), ('신사', '18:50:00')])
        self.trip('신분당선', 'B012', [('광교', '18:06:00'), ('광교중앙', '18:09:00'), ('상현', '18:12:00'), ('신사', '18:56:00')])
        self.trip('신분당선', 'B001', [('신사', '17:00:00'), ('광교', '17:50:00')])
        self.seen('신분당선', '1', 0, '2', '광교', '신사')
        self.seen('신분당선', '1', 220, '1', '광교중앙', '신사')
        self.seen('신분당선', '1', 410, '1', '상현', '신사')
        self.assertEqual(self.delays(), [('광교중앙', 'matched_observation_interval', 40.0, 'origin_pairing'),
                                         ('상현', 'matched_observation_interval', 50.0, 'origin_pairing')])

    def test_number_reused_by_next_run_pairs_again(self):
        # 신분당선 실시간 번호는 차량이다. 신사 도착 후 종착역이 광교로 바뀌면 새 운행으로 다시 짝짓는다.
        self.trip('신분당선', 'B010', [('광교', '18:00:00'), ('광교중앙', '18:03:00'), ('신사', '18:10:00')])
        self.trip('신분당선', 'B011', [('신사', '18:15:00'), ('강남', '18:18:00'), ('광교', '18:25:00')])
        self.seen('신분당선', '1', 0, '2', '광교', '신사')
        self.seen('신분당선', '1', 200, '1', '광교중앙', '신사')
        self.seen('신분당선', '1', 610, '1', '신사', '신사')
        self.seen('신분당선', '1', 900, '2', '신사', '광교')
        self.seen('신분당선', '1', 1110, '1', '강남', '광교')
        self.assertEqual([r[:3] for r in self.delays()], [
            ('광교중앙', 'matched_observation_interval', 20.0),
            ('신사', 'matched_observation_interval', 10.0),       # 종착역 도착은 사용한다
            ('강남', 'matched_observation_interval', 30.0)])

    def test_ambiguous_pairing_is_not_guessed(self):
        self.trip('신분당선', 'B010', [('광교', '18:00:00'), ('광교중앙', '18:03:00'), ('신사', '18:50:00')])
        self.trip('신분당선', 'B012', [('광교', '18:00:50'), ('광교중앙', '18:03:50'), ('신사', '18:50:50')])
        self.seen('신분당선', '1', 0, '2', '광교', '신사')
        self.seen('신분당선', '1', 205, '1', '광교중앙', '신사')
        self.assertEqual(self.delays(), [('광교중앙', 'ambiguous_origin_pairing', None, None)])

    def test_run_not_seen_from_origin_is_not_paired(self):
        # 수집 시작 전부터 달리던 열차: 출발역을 떠나는 장면이 없다
        self.trip('신분당선', 'B010', [('광교', '18:00:00'), ('광교중앙', '18:03:00'), ('상현', '18:06:00'), ('신사', '18:50:00')])
        self.seen('신분당선', '1', 0, '2', '광교중앙', '신사')
        self.seen('신분당선', '1', 360, '1', '상현', '신사')
        self.assertEqual(self.delays(), [('상현', 'origin_not_observed', None, None)])

    def test_airport_express_nonstop_45_minutes_stays_one_run(self):
        # 공항철도 직통: 서울역 출발 후 약 44분 동안 관측이 없다. 운행이 잘리지 않고 직통 운행과 끝까지 짝지어야 한다.
        # 같은 시각 인천공항1터미널에 서는 일반 열차(더 가까운 시각)가 있어도 급행 여부가 달라 후보가 아니다.
        self.trip('공항철도', 'A1001', [('서울', '18:00:00'), ('인천공항1터미널', '18:43:00'), ('인천공항2터미널', '18:51:00')], '직통')
        self.trip('공항철도', 'A1003', [('서울', '18:30:00'), ('인천공항1터미널', '19:13:00'), ('인천공항2터미널', '19:21:00')], '직통')
        self.trip('공항철도', 'A2001', [('서울', '17:38:00'), ('공덕', '17:42:00'), ('인천공항1터미널', '18:44:10'),
                                         ('인천공항2터미널', '18:52:00')])
        self.seen('공항철도', '1001', 0, '2', '서울역', '인천공항2터미널', express='1')
        self.seen('공항철도', '1001', 2640, '1', '인천공항1터미널', '인천공항2터미널', express='1')
        self.seen('공항철도', '1001', 3090, '1', '인천공항2터미널', '인천공항2터미널', express='1')
        self.assertEqual(self.delays(), [
            ('인천공항1터미널', 'matched_observation_interval', 60.0, 'origin_pairing'),
            ('인천공항2터미널', 'matched_observation_interval', 30.0, 'origin_pairing')])

    def test_train_already_running_when_collection_starts_is_not_paired(self):
        # 12/17 신분당선 11번: 수집이 시작될 때(17:50) 광교발 열차가 판교에 있었다. 판교발 운행도 있지만 짝짓지 않는다.
        # 수집 도중에 광교에서 새로 출발한 운행은 그대로 짝짓는다.
        self.trip('신분당선', 'B020', [('판교', '17:52:00'), ('청계산입구', '17:56:00'), ('신사', '18:20:00')])
        self.trip('신분당선', 'B010', [('광교', '18:00:00'), ('광교중앙', '18:03:00'), ('신사', '18:50:00')])
        self.seen('신분당선', '11', -590, '2', '판교', '신사')         # 첫 수집으로부터 10초
        self.seen('신분당선', '11', -280, '1', '청계산입구', '신사')
        self.seen('신분당선', '1', 0, '2', '광교', '신사')            # 첫 수집으로부터 10분
        self.seen('신분당선', '1', 200, '1', '광교중앙', '신사')
        self.assertEqual(self.delays(), [('청계산입구', 'origin_not_observed', None, None),
                                         ('광교중앙', 'matched_observation_interval', 20.0, 'origin_pairing')])

    def test_airport_runs_from_geomam_are_excluded(self):
        self.trip('공항철도', 'A3001', [('검암', '18:00:00'), ('계양', '18:05:00'), ('서울', '18:40:00')])
        self.seen('공항철도', '3001', 0, '2', '검암', '서울')
        self.seen('공항철도', '3001', 300, '1', '계양', '서울')
        self.assertEqual(self.delays(), [('계양', 'origin_pairing_excluded', None, None)])

    def test_express_passing_station_is_not_matched(self):
        # 9호선 급행은 서지 않는 일반역에도 '도착'이 찍힌다. 그 역은 짝짓지 않고, 다음 급행역부터 짝짓는다.
        self.trip('9호선', '9501', [('김포공항', '18:00:00'), ('마곡나루(서울식물원)', '18:04:00'), ('가양', '18:08:00'),
                                     ('중앙보훈병원', '19:00:00')], '급행')
        self.seen('9호선', '9501', 0, '2', '김포공항', '중앙보훈병원', express='1')
        self.seen('9호선', '9501', 120, '1', '공항시장', '중앙보훈병원', express='1')
        self.seen('9호선', '9501', 270, '1', '마곡나루', '중앙보훈병원', express='1')
        self.seen('9호선', '9501', 500, '1', '가양', '중앙보훈병원', express='1')
        self.assertEqual([r[:3] for r in self.delays()], [
            ('공항시장', 'unmatched_timetable', None),
            ('마곡나루(서울식물원)', 'matched_observation_interval', 30.0),
            ('가양', 'matched_observation_interval', 20.0)])

    def test_other_lines_unchanged_by_origin_pairing(self):
        # 출발역 기준 짝짓기를 끈 결과와 켠 결과가 9호선 밖에서는 행 단위로 같아야 한다.
        from unittest import mock
        from src.subway_collect import derive
        with self.store.db:
            for station, clock in [('역삼', '18:00:30'), ('강남', '18:02:00')]:
                self.store.insert('timetable', dict(event_id='tt-'+station, fetched_date='2026-11-10', line='2호선',
                    train_no='2001', station_name=station, direction='0', day_type='평일', arrival_time=clock,
                    payload_json=dumps({'dptreStnNm': '시청', 'arvlStnNm': '성수'})))
                self.store.insert('timetable', dict(event_id='tk-'+station, fetched_date='2026-11-10', line='4호선',
                    train_no='K4626', station_name=station, direction='0', day_type='평일', arrival_time=clock,
                    payload_json=dumps({'dptreStnNm': '오이도', 'arvlStnNm': '성수'})))
        self.trip('우이신설선', 'U2001', [('신설동', '18:00:00'), ('보문', '18:02:00'), ('성신여대입구', '18:04:00')])
        self.trip('9호선', '9001', [('개화', '18:00:00'), ('김포공항', '18:05:00'), ('중앙보훈병원', '19:00:00')])
        for seconds, station in [(10, '역삼'), (150, '강남')]:
            self.seen('2호선', '2001', seconds, '1', station, '성수')
            self.seen('4호선', '4626', seconds, '1', station, '성수')
        for seconds, station in [(0, '신설동'), (130, '보문'), (250, '성신여대입구')]:
            self.seen('우이신설선', '2001', seconds, '1' if seconds else '2', station, '성신여대입구')
        self.seen('9호선', '7777', 0, '2', '개화', '중앙보훈병원')
        self.seen('9호선', '7777', 330, '1', '김포공항', '중앙보훈병원')
        query = ('SELECT d.line, d.station_name, d.match_status, d.delay_seconds, d.match_method, d.timetable_event_id '
                 'FROM delays d ORDER BY d.line, d.observed_at')
        with mock.patch.object(derive, 'ORIGIN_PAIRING_LINES', frozenset()):
            match_delays(self.store, '2026-11-10')
            before = [tuple(r) for r in self.store.db.execute(query)]
        match_delays(self.store, '2026-11-10')
        after = [tuple(r) for r in self.store.db.execute(query)]
        others = lambda rows: [r for r in rows if r[0] != '9호선']
        self.assertEqual(others(before), others(after))
        self.assertEqual({r[0] for r in others(after)}, {'2호선', '4호선', '우이신설선'})
        self.assertIn(('2호선', '강남', 'matched_observation_interval', 30.0, 'exact', 'tt-강남'), after)
        self.assertIn(('4호선', '강남', 'matched_observation_interval', 30.0, 'korail_k_number', 'tk-강남'), after)
        nine = [r for r in after if r[0] == '9호선']
        self.assertEqual(nine, [('9호선', '김포공항', 'matched_observation_interval', 30.0, 'origin_pairing', 'trip-9호선-9001-1')])


class StatisticsTests(Fixture):
    def test_export_partition_and_no_duplicates(self):
        self.save(0)
        folder = self.store.export('2026-11-10')
        self.store.export('2026-11-10')
        self.assertIn('dow=TUE',str(folder))
        self.assertEqual(len((folder/'positions.csv').read_text(encoding='utf-8-sig').splitlines()),2)


class FakeResponse:
    status = 200
    def __init__(self, doc): self.body = json.dumps(doc).encode()
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self): return self.body


class ReliabilityTests(Fixture):
    def test_http_error_body_archived_without_credentials(self):
        def fail(*args,**kwargs):
            raise HTTPError('https://example.test/secretABC',400,'bad',{},io.BytesIO(b'{"code":9000,"echo":"secretABC"}'))
        client=Client(self.config,self.store,lambda _:True,clock=lambda:TUESDAY,opener=fail)
        client.keys={'DATA_GO_KR_API_KEY':'secretABC'}
        self.assertIsNone(client.fetch('data_go_kr','timetable','1','https://example.test',public_response,attempts=1))
        row=self.store.db.execute('SELECT * FROM requests').fetchone()
        self.assertEqual(row['http_status'],400)
        self.assertEqual(row['outcome'],'failed')
        with gzip.open(self.root/row['raw_path'],'rt',encoding='utf8') as f: raw=f.read()
        self.assertNotIn('secretABC',raw)
        self.assertIn('9000',raw)

    def test_position_pagination_does_not_drop_boundary_row(self):
        self.config.values['lines'] = ['2호선']  # 실제 설정의 노선 수와 무관하게 페이지 경계만 검증
        runner = Runner(self.config,self.store,clock=lambda:TUESDAY)
        # Use synthetic pages and a frozen clock, no real network or credentials.
        from unittest.mock import patch
        urls=[]
        def fetch(*args,**kwargs):
            urls.append(args[3])
            return [self.row(train_marker=len(urls))],1001
        runner.client.fetch=fetch
        with patch('src.subway_collect.runner.load_keys',return_value={'SEOUL_SUBWAY_API_KEY':'test'}):
            runner.positions()
        self.assertEqual(len(urls),2)
        self.assertIn('/1/1000/',urls[0])
        self.assertIn('/1001/2000/',urls[1])

    def test_duplicate_runner_lock_is_rejected(self):
        from src.subway_collect.cli import lock_file
        with lock_file(self.store.data):
            with self.assertRaises(RuntimeError):
                with lock_file(self.store.data):
                    self.fail('Second runner acquired lock')

    def test_retry_budget_survives_restart_and_resets_next_day(self):
        self.config.values['daily_budgets']['seoul_subway'] = 2
        calls = []
        def fail(*args,**kwargs):
            calls.append(1); raise URLError('not logged secret')
        client = Client(self.config,self.store,lambda _:True,clock=lambda:TUESDAY,opener=fail,sleep=lambda _:None)
        client.fetch('seoul_subway','positions','2','http://example.test',position_response)
        self.assertEqual(len(calls),2)
        self.store.close(); self.store = Store(self.root)
        self.assertIsNone(self.store.begin_request('seoul_subway','positions','2',TUESDAY,2))
        self.assertIsNotNone(self.store.begin_request('seoul_subway','positions','2',TUESDAY+timedelta(days=1),2))

    def test_outside_window_and_stop_prevent_requests(self):
        client = Client(self.config,self.store,lambda _:False,clock=lambda:TUESDAY,
                        opener=lambda *a,**k: self.fail('network called'))
        self.assertIsNone(client.fetch('data_go_kr','timetable','1','http://example.test',public_response))
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM requests').fetchone()[0],0)

    def test_response_secret_redacted_from_disk(self):
        doc = {'header':{'resultCode':'00'},'body':{'totalCount':0},'echo':'superSecret123'}
        client = Client(self.config,self.store,lambda _:True,clock=lambda:TUESDAY,
                        opener=lambda *a,**k: FakeResponse(doc))
        client.keys = {'DATA_GO_KR_API_KEY':'superSecret123'}
        self.assertIsNotNone(client.fetch('data_go_kr','timetable','1','http://example.test',public_response))
        path = next((self.root/'data/raw').rglob('*.gz'))
        with gzip.open(path,'rt',encoding='utf8') as f: raw = f.read()
        self.assertNotIn('superSecret123',raw)

    def test_auth_failure_does_not_disable_other_government_dataset(self):
        calls = []
        def fake(*a,**k):
            calls.append(1)
            return FakeResponse({'header':{'resultCode':'30'}} if len(calls)==1 else {'header':{'resultCode':'00'},'body':{'totalCount':0}})
        client = Client(self.config,self.store,lambda _:True,clock=lambda:TUESDAY,opener=fake)
        client.fetch('data_go_kr','notices','1','http://example.test',public_response)
        self.assertIsNotNone(client.fetch('data_go_kr','timetable','1','http://example.test',public_response))
        self.assertEqual(len(calls),2)

    def test_timetable_uses_official_required_parameters(self):
        self.config.values['lines'] = ['2호선']
        runner = Runner(self.config,self.store,clock=lambda:TUESDAY)
        runner.keys={'DATA_GO_KR_API_KEY':'test'}
        urls=[]
        def fetch(*args,**kwargs):
            urls.append(args[3]); return [],0
        runner.client.fetch=fetch
        self.assertTrue(runner.timetable_step())
        from urllib.parse import urlparse, parse_qs
        query=parse_qs(urlparse(urls[0]).query)
        self.assertEqual(query['tmprTmtblYn'],['N'])
        self.assertEqual(query['upbdnbSe'],['내선'])
        self.assertEqual(query['wkndSe'],['평일'])



class NewSourceTests(Fixture):
    def test_line_scope_rejects_out_of_service_lines(self):
        self.config.values['lines'] = ['2호선', '99호선']
        with self.assertRaises(ValueError):
            self.config.validate()

    def test_positions_polls_only_requested_line(self):
        from unittest.mock import patch
        runner = Runner(self.config,self.store,clock=lambda:TUESDAY)
        urls=[]
        runner.client.fetch=lambda *a,**k: (urls.append(a[3]), ([],0))[1]
        with patch('src.subway_collect.runner.load_keys',return_value={'SEOUL_SUBWAY_API_KEY':'test','SEOUL_OPEN_API_KEY':'','DATA_GO_KR_API_KEY':''}):
            runner.positions(['3호선'])
        self.assertEqual(len(urls),1)
        self.assertIn('3%ED%98%B8%EC%84%A0',urls[0])

    def test_arrival_samples_keep_only_service_lines(self):
        self.config.values['lines']=['2호선']
        rows=[dict(subwayId='1002',statnId='1002000222',statnNm='강남',btrainNo='2001',updnLine='내선',arvlCd='1',recptnDt='2026-11-10 18:00:05'),
              dict(subwayId='1009',statnId='1009000925',statnNm='신논현',btrainNo='9001',updnLine='상행',arvlCd='1',recptnDt='2026-11-10 18:00:05')]
        self.assertEqual(save_arrival_samples(self.store,self.config,rows,TUESDAY),1)
        self.assertEqual(save_arrival_samples(self.store,self.config,rows,TUESDAY),0)
        row=self.store.db.execute('SELECT * FROM arrival_samples').fetchone()
        self.assertEqual((row['line'],row['train_no'],row['arrival_code']),('2호선','2001','1'))

    def test_all_19_realtime_lines_are_accepted(self):
        from src.subway_collect.config import LINE_IDS
        self.assertEqual(len(LINE_IDS),19)
        self.config.values['lines']=list(LINE_IDS)
        self.config.validate()

    def test_new_lines_and_express_arrival_fields_are_kept(self):
        from src.subway_collect.config import LINE_IDS
        rows=[dict(subwayId=code,statnId=code+'0001',statnNm='테스트역',btrainNo='T'+code,
                   updnLine='상행',arvlCd='3',recptnDt=TUESDAY.isoformat(),
                   btrainSttus='급행' if name=='9호선' else '일반',barvlDt='125')
              for name,code in LINE_IDS.items()]
        self.assertEqual(save_arrival_samples(self.store,self.config,rows,TUESDAY),19)
        row=self.store.db.execute("SELECT train_type,eta_seconds FROM arrival_samples WHERE line='9호선'").fetchone()
        self.assertEqual(tuple(row),('급행',125))

    def test_position_express_special_and_unknown_are_distinct(self):
        for i,(code,kind) in enumerate((('0','일반'),('1','급행'),('7','특급'),('9',None),(None,None))):
            row=self.row(directAt=code)
            row['trainNo']=str(9000+i)
            save_positions(self.store,self.config,[row],TUESDAY,'9호선')
            got=self.store.db.execute('SELECT express_code,train_type FROM positions WHERE train_no=?',(row['trainNo'],)).fetchone()
            self.assertEqual(tuple(got),(code,kind))

    def test_requested_lines_keep_both_local_and_express_trains(self):
        from src.subway_collect.config import LINE_IDS
        lines=['1호선','4호선','경의중앙선','수인분당선','9호선']
        arrival_rows=[]
        for line in lines:
            for i,(code,kind) in enumerate((('0','일반'),('1','급행'))):
                row=self.row(directAt=code)
                # Train numbers may overlap across operators; line identity must survive.
                row['trainNo']=str(100+i)
                save_positions(self.store,self.config,[row],TUESDAY,line)
                arrival_rows.append(dict(subwayId=LINE_IDS[line],statnId=row['statnId'],
                    statnNm=row['statnNm'],btrainNo=row['trainNo'],updnLine='상행',arvlCd='1',
                    recptnDt=TUESDAY.isoformat(),btrainSttus=kind,barvlDt='120'))
        self.assertEqual(save_arrival_samples(self.store,self.config,arrival_rows,TUESDAY),10)
        expected={(line,kind,1) for line in lines for kind in ('일반','급행')}
        for table in ('positions','arrival_samples'):
            got={tuple(r) for r in self.store.db.execute(f'SELECT line,train_type,count(*) FROM {table} GROUP BY line,train_type')}
            self.assertEqual(got,expected)

    def test_new_lines_are_not_sent_to_the_metro_only_timetable_api(self):
        runner=Runner(self.config,self.store,clock=lambda:TUESDAY)
        runner.keys={'DATA_GO_KR_API_KEY':'test'}
        self.config.values['lines']=['9호선','GTX-A','경의중앙선','서해선']
        runner.client.fetch=lambda *args,**kwargs: self.fail('unsupported timetable call')
        self.assertFalse(runner.timetable_step())

    def test_expanded_collection_fits_the_daily_budget(self):
        from src.subway_collect.config import minutes
        v=self.config.values
        seconds=sum((minutes(b)-minutes(a))*60 for a,b in v['windows'])
        calls=len(v['lines'])*seconds/v['position_interval_seconds']+seconds/v['arrival_sample_seconds']
        self.assertLessEqual(calls,v['daily_budgets']['seoul_subway'])

    def test_arrival_and_open_api_errors_are_not_empty_success(self):
        with self.assertRaises(SourceError):
            arrival_response({'errorMessage':{'code':'ERROR-337'}})
        self.assertEqual(arrival_response({'errorMessage':{'code':'INFO-200'}}),([],0))
        parse=seoul_open_response('CardSubwayTime')
        with self.assertRaises(SourceError):
            parse({'RESULT':{'CODE':'INFO-100'}})
        self.assertEqual(parse({'CardSubwayTime':{'list_total_count':1,'RESULT':{'CODE':'INFO-000'},'row':[{'a':1}]}}),([{'a':1}],1))

    def test_boarding_months_wait_for_fifth_day_release(self):
        self.config.values['boarding_volume_months']=2
        runner=Runner(self.config,self.store,clock=lambda:TUESDAY)
        self.assertEqual(runner.boarding_months(datetime(2026,11,4,tzinfo=KST)),['202609','202608'])
        self.assertEqual(runner.boarding_months(datetime(2026,11,5,tzinfo=KST)),['202610','202609'])
        self.assertEqual(runner.boarding_months(datetime(2026,1,10,tzinfo=KST)),['202512','202511'])

    def test_boarding_volume_pages_then_stops(self):
        self.config.values['boarding_volume_months']=1
        runner=Runner(self.config,self.store,clock=lambda:TUESDAY)
        runner.keys={'SEOUL_OPEN_API_KEY':'test'}
        urls=[]
        runner.client.fetch=lambda *a,**k: (urls.append(a[3]), ([{'n':len(urls)}],1500))[1]
        self.assertTrue(runner.boarding_volume_step())
        self.assertTrue(runner.boarding_volume_step())
        self.assertFalse(runner.boarding_volume_step())
        self.assertIn('/CardSubwayTime/1/1000/202610',urls[0])
        self.assertIn('/CardSubwayTime/1001/2000/202610',urls[1])
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM boarding_volume').fetchone()[0],2)

    def test_unpublished_boarding_month_is_retried_next_day(self):
        self.config.values['boarding_volume_months']=1
        day=[TUESDAY]
        runner=Runner(self.config,self.store,clock=lambda:day[0])
        runner.keys={'SEOUL_OPEN_API_KEY':'test'}
        calls=[]
        runner.client.fetch=lambda *a,**k: (calls.append(1), ([],0))[1]
        self.assertTrue(runner.boarding_volume_step())
        self.assertFalse(runner.boarding_volume_step())
        day[0]=TUESDAY+timedelta(days=1)
        self.assertTrue(runner.boarding_volume_step())
        self.assertEqual(len(calls),2)

    def test_reference_csv_cp949_loaded_once_with_original_columns(self):
        from src.subway_collect.reference import load_reference
        path=self.root/'transfer.csv'
        path.write_bytes('환승역명,환승노선,환승거리,환승소요시간\n시청,1호선→2호선,250,3:40\n'.encode('cp949'))
        first=load_reference(self.store,'transfer_times',path)
        self.assertEqual((first['status'],first['encoding'],first['rows']),('loaded','cp949',1))
        self.assertEqual(load_reference(self.store,'transfer_times',path)['status'],'already_loaded')
        row=json.loads(self.store.db.execute('SELECT payload_json FROM reference_rows').fetchone()[0])
        self.assertEqual(row['환승소요시간'],'3:40')
        with self.assertRaises(ValueError):
            load_reference(self.store,'weather',path)

    def test_timetable_direction_uses_position_api_codes(self):
        self.config.values['lines'] = ['2호선']
        runner = Runner(self.config,self.store,clock=lambda:TUESDAY)
        runner.keys = {'DATA_GO_KR_API_KEY':'test'}
        rows = [dict(trainno='2001',stnNm='강남',upbdnbSe='외선',trainArvlTm='18:00:40'),
                dict(trainno='2002',stnNm='강남',upbdnbSe='내선',trainArvlTm='18:01:40')]
        runner.client.fetch = lambda *a,**k: (rows,2)
        runner.timetable_step()
        got = dict(self.store.db.execute('SELECT train_no,direction FROM timetable').fetchall())
        self.assertEqual(got, {'2001':'1','2002':'0'})  # 외선=1, 내선=0 (위치 API updnLine과 같은 코드)

    def test_direction_only_mismatch_is_reported_not_guessed(self):
        self.save(0,'0'); self.save(30,'1')  # 위치 방향 '1'
        with self.store.db:
            self.store.insert('timetable',dict(event_id='tt',fetched_date='2026-11-10',line='2호선',train_no='2001',
                station_name='강남',direction='0',arrival_time='18:00:40',payload_json='{}'))
        match_delays(self.store,'2026-11-10')
        row = self.store.db.execute('SELECT match_status,delay_seconds FROM delays').fetchone()
        self.assertEqual((row[0],row[1]),('direction_mismatch',None))

    def station_case(self, line, observed_name, timetable_name, train='5001'):
        with self.store.db:
            self.store.insert('timetable',dict(event_id=f'tt-{line}-{timetable_name}',fetched_date='2026-11-10',line=line,train_no=train,
                station_name=timetable_name,direction='1',arrival_time='18:00:40',payload_json='{}'))
        for sec, status in ((0,'0'),(30,'1')):
            row = dict(trainNo=train, statnId='x', statnNm=observed_name, updnLine='1', trainSttus=status,
                       recptnDt=(TUESDAY+timedelta(seconds=sec)).strftime('%Y-%m-%d %H:%M:%S'))
            save_positions(self.store, self.config, [row], TUESDAY+timedelta(seconds=sec+1), line)
        match_delays(self.store, '2026-11-10')
        return self.store.db.execute('SELECT match_status, station_name FROM delays WHERE line=?', (line,)).fetchone()

    def test_station_note_in_parentheses_is_matched(self):
        self.assertEqual(tuple(self.station_case('5호선','천호(풍납토성)','천호')), ('matched_observation_interval','천호'))

    def test_line_specific_alias_only_when_timetable_has_it(self):
        self.assertEqual(tuple(self.station_case('7호선','총신대입구(이수)','이수','7001')), ('matched_observation_interval','이수'))

    def test_alias_matches_timetable_name_with_its_own_note(self):
        self.assertEqual(tuple(self.station_case('7호선','뚝섬유원지','자양(뚝섬한강공원)','7002')), ('matched_observation_interval','자양(뚝섬한강공원)'))

    def test_unknown_station_name_stays_unmatched(self):
        self.assertEqual(self.station_case('6호선','없는역','다른역','6001')[0], 'unmatched_timetable')

    def trip_case(self, line, observed_train, rows, terminal):
        """rows = [(train_no, station, arrival_time, destination, linked_to)]. 관측: 강남, 18:00:30 도착, 종착역 terminal."""
        with self.store.db:
            for i, (tr, st, t, dest, nxt) in enumerate(rows):
                self.store.insert('timetable', dict(event_id=f'trip-{line}-{i}', fetched_date='2026-11-10', line=line, train_no=tr,
                    station_name=st, direction='1', arrival_time=t, payload_json=dumps({'arvlStnNm': dest, 'lnkgTrainno': nxt})))
        for sec, status in ((0,'0'),(30,'1')):
            row = dict(trainNo=observed_train, statnId='x', statnNm='강남', updnLine='1', trainSttus=status, statnTnm=terminal,
                       recptnDt=(TUESDAY+timedelta(seconds=sec)).strftime('%Y-%m-%d %H:%M:%S'))
            save_positions(self.store, self.config, [row], TUESDAY+timedelta(seconds=sec+1), line)
        match_delays(self.store, '2026-11-10')
        return tuple(self.store.db.execute('SELECT match_status, match_method, delay_seconds FROM delays WHERE line=?', (line,)).fetchone())

    def test_exact_number_with_same_destination(self):
        self.assertEqual(self.trip_case('3호선','3259',[('3259','강남','18:00:40','대화',None)],'대화'), ('matched_observation_interval','exact',-10))

    def test_exact_number_but_other_destination_is_not_trusted(self):
        self.assertEqual(self.trip_case('3호선','3259',[('3259','강남','18:00:40','오금',None)],'대화')[:2], ('destination_mismatch',None))

    def test_linked_trainno_after_turnaround_needs_same_destination(self):
        rows = [('3257','대화','17:20:00','대화','3259'), ('3259','강남','18:00:40','오금',None)]
        self.assertEqual(self.trip_case('3호선','3257',rows,'오금'), ('matched_observation_interval','linked_trainno',-10))

    def test_linked_trainno_with_other_destination_stays_unmatched(self):
        rows = [('3257','대화','17:20:00','대화','3259'), ('3259','강남','18:00:40','오금',None)]
        self.assertEqual(self.trip_case('3호선','3257',rows,'수서')[0], 'unmatched_timetable')

    def test_korail_k_numbers(self):
        self.assertEqual(self.trip_case('4호선','4626',[('K4626','강남','18:00:40','오이도',None)],'오이도')[:2], ('matched_observation_interval','korail_k_number'))
        self.assertEqual(self.trip_case('1호선','0473',[('K473','강남','18:00:40','인천',None)],'인천')[:2], ('matched_observation_interval','korail_k_number'))

    def test_line2_first_digit_with_terminal_alias(self):
        self.assertEqual(self.trip_case('2호선','3308',[('2308','강남','18:00:40','성수',None)],'성수종착'), ('matched_observation_interval','line2_first_digit',-10))

    def test_loop_terminal_name_matches(self):
        self.assertEqual(self.trip_case('6호선','6217',[('6217','강남','18:00:40','응암',None)],'응암순환(상선)')[:2], ('matched_observation_interval','exact'))

    def test_inferred_match_an_hour_off_is_not_used_as_delay(self):
        self.assertEqual(self.trip_case('1호선','1118',[('K1118','강남','17:01:30','용산',None)],'용산'), ('unverified_large_delay',None,None))

    def test_exact_match_keeps_large_real_delay(self):
        self.assertEqual(self.trip_case('5호선','5118',[('5118','강남','17:30:30','방화',None)],'방화'), ('matched_observation_interval','exact',1800))

    def test_k_number_without_known_destination_is_not_used(self):
        self.assertEqual(self.trip_case('3호선','3255',[('3255K','강남','18:00:40','대화',None)],None)[0], 'unmatched_timetable')

    def test_periodic_export_skips_positions(self):
        self.save(0)
        folder=self.store.export('2026-11-10',include_positions=False)
        self.assertFalse((folder/'positions.csv').exists())
        self.assertTrue((folder/'arrival_samples.csv').exists())


if __name__ == '__main__':
    unittest.main()
