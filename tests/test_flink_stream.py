"""Flink 실시간 처리(pipelines/streaming/flink/yeoyu_stream.py)의 순수 처리 테스트. Flink 없이 돈다.

핵심: 같은 위치 기록을 넣었을 때 Flink 쪽 결과가 지금 코드와 같아야 한다.
- arrivals: 수집기 save_positions가 만든 것과 행 단위로 같다
- delays: 지연 처리(match_delays)가 만든 것과 행 단위로 같다
- Redis: stream_state.Processor와 같은 키·지연 값
"""
from datetime import timedelta
import json
from pathlib import Path
import sys
import unittest

from tests.test_collection import Fixture, TUESDAY
from tests.test_stream_state import MemoryCache
from src.subway_collect.derive import DelayMatcher, match_delays, save_positions
from src.subway_collect.kafka_stream import position_event
from src.subway_collect.stream_state import snapshot

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pipelines' / 'streaming' / 'flink'))
import yeoyu_stream  # noqa: E402

ARRIVAL_COLUMNS = ('event_id', 'date_kst', 'dow', 'line', 'train_no', 'station_id', 'station_name',
                   'direction', 'observed_at', 'quality', 'destination', 'position_event_id')
DELAY_COLUMNS = ('arrival_id', 'date_kst', 'dow', 'line', 'train_no', 'station_name', 'observed_at',
                 'scheduled_at', 'delay_seconds', 'match_status', 'timetable_event_id', 'match_method')


class FlinkStreamTests(Fixture):
    def setUp(self):
        super().setUp()
        self.current = TUESDAY + timedelta(seconds=31)
        with self.store.db:
            for train, gangnam, yeoksam in (('2001', '175930', '180130'), ('2003', '180200', '180400')):
                for station, at in (('강남', gangnam), ('역삼', yeoksam)):
                    self.store.insert('timetable', dict(event_id=f'schedule-{train}-{station}', fetched_date='2026-11-10',
                        line='2호선', train_no=train, station_name=station, direction='1',
                        arrival_time=at, departure_time=at, payload_json='{}'))

    def logic(self, cache=None):
        return yeoyu_stream.TrainStream(self.store, lambda date: DelayMatcher(self.store, date, self.config),
                                        cache, clock=lambda: self.current)

    def collect(self, seconds, status='0', train='2001', station=('1002000222', '강남'), destination='성수'):
        """수집기 경로 그대로 저장 (positions + 수집기의 arrivals)."""
        row = self.row(seconds, status, statnTnm=destination)
        row.update(trainNo=train, statnId=station[0], statnNm=station[1])
        save_positions(self.store, self.config, [row], TUESDAY + timedelta(seconds=seconds + 1), '2호선')

    def events(self):
        rows = self.store.db.execute('SELECT id AS relay_rowid,* FROM positions ORDER BY id').fetchall()
        return [json.loads(position_event(row)[1]) for row in rows]

    def table(self, name, columns, key):
        rows = self.store.db.execute(f'SELECT {",".join(columns)} FROM {name} ORDER BY {key}').fetchall()
        return [tuple(row) for row in rows]

    def legacy_then_flink(self, events=None, restart_every=None):
        """지금 코드(수집기 + match_delays) 결과를 받아 두고 지운 뒤, Flink 처리로 다시 만들어 둘 다 돌려준다."""
        match_delays(self.store, '2026-11-10', self.config)
        legacy = (self.table('arrivals', ARRIVAL_COLUMNS, 'event_id'), self.table('delays', DELAY_COLUMNS, 'arrival_id'))
        events = events or self.events()
        with self.store.db:
            self.store.db.execute('DELETE FROM delays')
            self.store.db.execute('DELETE FROM arrivals')
        states, logic = {}, self.logic()
        for index, event in enumerate(events):
            if restart_every and index and index % restart_every == 0:
                states, logic = {}, self.logic()   # 체크포인트 없이 다시 시작: 상태를 DB에서 복구해야 한다
            key = yeoyu_stream.train_key(event)
            state, _ = logic.handle(event, states.get(key))
            if state is not None:
                states[key] = state
        flink = (self.table('arrivals', ARRIVAL_COLUMNS, 'event_id'), self.table('delays', DELAY_COLUMNS, 'arrival_id'))
        return legacy, flink

    def scenario(self):
        # 2001: 접근 → 강남 도착(1) → 같은 역 도착 반복 → 출발(2) → 역삼 도착
        for seconds, status in ((0, '0'), (30, '1'), (45, '1'), (60, '2')):
            self.collect(seconds, status)
        self.collect(150, '1', station=('1002000223', '역삼'))
        # 2003: 처음 본 기록이 이미 도착 → first_seen, 이어서 역삼 도착
        self.collect(20, '1', train='2003')
        self.collect(140, '0', train='2003')
        self.collect(160, '1', train='2003', station=('1002000223', '역삼'))
        # 2005: 시간표 없음 → unmatched_timetable
        self.collect(10, '0', train='2005')
        self.collect(40, '1', train='2005')

    def test_same_arrivals_and_delays_as_collector_and_delay_worker(self):
        self.scenario()
        legacy, flink = self.legacy_then_flink()
        self.assertEqual(len(legacy[0]), 5)  # 2001 강남·역삼, 2003 first_seen·역삼, 2005 강남
        self.assertEqual(flink, legacy)
        delays = {(row[4], row[5]): (row[8], row[9]) for row in flink[1]}
        self.assertEqual(delays[('2001', '강남')], (60.0, 'matched_observation_interval'))
        self.assertEqual(delays[('2001', '역삼')], (60.0, 'matched_observation_interval'))
        self.assertEqual(delays[('2003', '강남')], (None, 'first_seen'))
        self.assertEqual(delays[('2005', '강남')], (None, 'unmatched_timetable'))

    def test_restart_without_checkpoint_recovers_state_from_positions(self):
        self.scenario()
        legacy, flink = self.legacy_then_flink(restart_every=1)
        self.assertEqual(flink, legacy)

    def test_recovery_ignores_rows_collected_later(self):
        # 12/17 실데이터: API가 같은 열차를 1초 차이로 두 번 주고, 이른 관측(…32초)이 다음 수집에야 들어왔다.
        # 상태를 DB에서 복구할 때 그 나중 기록을 보면 첫 도착을 '같은 역 반복'으로 보고 놓친다.
        self.collect(33, '1')
        row = self.row(32, '1', statnTnm='성수')
        save_positions(self.store, self.config, [row], TUESDAY + timedelta(seconds=50), '2호선')
        first = self.events()[0]
        state, result = self.logic().handle(first, None)
        self.assertEqual(result, 'arrival')
        quality = self.store.db.execute('SELECT quality FROM arrivals').fetchone()[0]
        self.assertEqual(quality, 'first_seen')

    def test_replayed_and_reversed_events_change_nothing(self):
        self.scenario()
        events = self.events()
        replayed = events + events[:4] + list(reversed(events))
        legacy, flink = self.legacy_then_flink(replayed)
        self.assertEqual(flink, legacy)

    def test_missing_time_is_not_part_of_the_trajectory(self):
        self.collect(0, '0')
        self.collect(30, '1')
        events = self.events()
        broken = json.loads(json.dumps(events[0]))
        broken['position']['quality'] = 'missing_time'
        state, result = self.logic().handle(broken, None)
        self.assertEqual((state, result), (None, 'skipped_quality'))

    def test_live_redis_value_matches_stream_consumer(self):
        self.collect(0, '0')
        self.collect(30, '1')
        cache, states, logic = MemoryCache(), {}, None
        logic = self.logic(cache)
        for event in self.events():
            key = yeoyu_stream.train_key(event)
            states[key], _ = logic.handle(event, states.get(key))
        feed = snapshot(cache, self.current)
        self.assertEqual(feed['source'], 'kafka_redis')
        self.assertEqual(feed['positions'][0]['trainNo'], '2001')
        self.assertEqual(feed['delays'][0]['delay_seconds'], 60)
        self.assertEqual(feed['delays'][0]['direction'], '1')

    def test_old_positions_are_saved_but_not_shown_live(self):
        self.collect(0, '0')
        self.collect(30, '1')
        self.current = TUESDAY + timedelta(seconds=300)
        cache, logic, states = MemoryCache(), self.logic(MemoryCache()), {}
        logic.cache = cache
        for event in self.events():
            key = yeoyu_stream.train_key(event)
            states[key], _ = logic.handle(event, states.get(key))
        self.assertEqual(cache.rows, {})
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM delays').fetchone()[0], 1)

    def test_contract_violation_is_routed_to_invalid(self):
        self.collect(0, '0')
        event = self.events()[0]
        good = json.dumps(event)
        self.assertEqual(yeoyu_stream.parse(good)[0], yeoyu_stream.train_key(event))
        event['schema_version'] = 2
        self.assertEqual(yeoyu_stream.parse(json.dumps(event))[0], 'invalid')
        self.assertEqual(yeoyu_stream.parse('not json')[0], 'invalid')


if __name__ == '__main__':
    unittest.main()
