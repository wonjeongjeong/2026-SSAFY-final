"""Flink 실시간 처리: Kafka 위치 → 열차별 도착 판정 → 지연 계산 → PostgreSQL(arrivals·delays) + Redis(실시간 열차).

지금 세 곳에서 따로 하던 일을 한 작업으로 모은다.
- 도착 판정: 수집기 save_positions (src/subway_collect/derive.py) 와 같은 규칙
- 지연 계산: 지연 처리 프로세스 (maintenance.py) 와 같은 DelayMatcher
- 실시간 열차: Python 소비자 (stream_state.py) 와 같은 Redis 키·형식·저장 스크립트

규칙은 새로 만들지 않고 기존 모듈을 가져다 쓴다 (stream_state.py, derive.py는 고치지 않는다).

상태와 복구
- 열차별 직전 위치(관측 시각·역·상태)를 Flink 키 상태에 둔다. 키 = 운행일·노선·방향·열차번호 (Redis 키와 같다).
- 상태가 없으면(첫 실행, 체크포인트 없이 다시 시작) positions 표에서 직전 위치를 읽어 채운다.
  그래서 작업을 다시 띄워도 '처음 본 열차'로 잘못 판정하지 않는다.
- Kafka 오프셋은 체크포인트 때 커밋한다. 다시 읽는 기록은 같은 event_id로 저장되므로 결과가 바뀌지 않는다
  (arrivals는 ON CONFLICT DO NOTHING, delays는 upsert, Redis는 관측 시각이 더 새로울 때만 덮어쓴다).

순수 처리(TrainStream)는 Flink 없이 돈다: tests/test_flink_stream.py.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import sys
import time

ROOT = Path(os.environ.get('YEOYU_ROOT') or Path(__file__).resolve().parents[3])
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.subway_collect.config import now, source_time  # noqa: E402
from src.subway_collect.derive import arrival_quality  # noqa: E402
from src.subway_collect.storage import dumps, identity  # noqa: E402
from src.subway_collect.stream_state import FRESH, PREFIX, SAVE  # noqa: E402

TOPIC = 'subway.positions.raw.v1'
GROUP = 'yeoyu-flink-v1'
MATCHER_REFRESH_SECONDS = 30   # stream_state.Processor와 같다: 시간표가 바뀌었는지 30초마다 본다
LIVE_TTL_SECONDS = 180         # Redis 키 TTL (stream_state.SAVE와 같은 값)
STATE_TTL_HOURS = 30           # 열차별 상태는 운행일이 지나면 필요 없다
LOG = logging.getLogger('yeoyu.flink')


def train_key(event):
    p = event['position']
    return identity([p['date_kst'], p['line'], p['direction'], p['train_no']])


def validate(event):
    """stream_state.Processor와 같은 계약 검사. 어기면 ValueError."""
    if event.get('schema_version') != 1 or event.get('measurement_kind') != 'train_position':
        raise ValueError('Unsupported event contract')
    p, raw = event['position'], event['payload']
    for field in ('date_kst', 'line', 'direction', 'train_no', 'station_id', 'train_status'):
        if not isinstance(p.get(field), str):
            raise ValueError('Invalid position identity')
    if p['event_id'] != event['event_id'] or raw.get('trainNo') is None:
        raise ValueError('Invalid event identity')


def parse(value):
    """Kafka 메시지 → (키, 원문). 계약을 어긴 기록은 키 'invalid'로 보내 한곳에서 세고 버린다."""
    try:
        event = json.loads(value)
        validate(event)
        return train_key(event), value
    except (ValueError, KeyError, TypeError, AttributeError):
        return 'invalid', value


class TrainStream:
    """열차 한 대의 위치 기록을 순서대로 받아 도착·지연·실시간 상태를 만든다.

    store: Store (DelayMatcher 조회, arrivals·delays 저장, 상태 복구)
    matcher_for: 날짜 → DelayMatcher (stream_state.MatcherCache)
    cache: Redis (없으면 실시간 저장을 건너뛴다. 지난 기록 재생 검증용)
    """

    def __init__(self, store, matcher_for, cache=None, clock=now, write_db=True):
        self.store, self.matcher_for, self.cache, self.clock = store, matcher_for, cache, clock
        self.write_db = write_db
        self._matcher, self.matcher_date, self.refresh_at = None, None, 0

    # --- 상태 복구 -------------------------------------------------------------
    def recover(self, p, observed):
        """Flink 상태가 없을 때: 같은 운행일·노선·열차·방향의 바로 앞 위치 (수집기 trajectory와 같은 기준).

        이 기록보다 먼저 '수집된' 것만 본다. API가 같은 열차를 1초 차이로 두 번 주고 이른 쪽이 나중에 수집되는
        경우가 있어서, 관측 시각만 보면 아직 받지 않은 기록으로 판정하게 된다 (12/17 실데이터 4건).
        """
        row = self.store.db.execute(
            "SELECT observed_at, station_id, train_status FROM positions "
            "WHERE date_kst=? AND line=? AND train_no=? AND direction=? AND quality IN ('ok','fresh') "
            "AND observed_at IS NOT NULL AND observed_at<? AND collected_at<? "
            "ORDER BY observed_at DESC LIMIT 1",
            (p['date_kst'], p['line'], p['train_no'], p['direction'], observed.isoformat(),
             p['collected_at'])).fetchone()
        if row is None:
            return None
        return dict(observed_at=row['observed_at'], station_id=row['station_id'],
                    train_status=row['train_status'], delay=None)

    def matcher(self, date):
        tick = time.monotonic()
        if self._matcher is None or self.matcher_date != date or tick >= self.refresh_at:
            self._matcher = self.matcher_for(date)
            self.matcher_date, self.refresh_at = date, tick + MATCHER_REFRESH_SECONDS
        return self._matcher

    # --- 한 건 처리 -------------------------------------------------------------
    def handle(self, event, state):
        """→ (새 상태, 결과). 결과: arrival | position | duplicate_or_reversed | skipped_quality"""
        p, raw = event['position'], event['payload']
        observed = source_time(event.get('source_timestamp'))
        # 수집기와 같다: 기록 시각이 있는 정상 위치('ok')만 궤적에 쓴다 ('fresh'는 옛 SQLite 시절 이름)
        if observed is None or p.get('quality') not in ('ok', 'fresh') or p.get('observed_at') != event['source_timestamp']:
            return state, 'skipped_quality'
        if state is None:
            state = self.recover(p, observed)
        previous_time = source_time(state['observed_at']) if state else None
        if previous_time and observed <= previous_time:
            return state, 'duplicate_or_reversed'

        delay = state.get('delay') if state else None
        if delay and (observed - source_time(delay['observed_at'])).total_seconds() > FRESH:
            delay = None
        # 상태 1 = 도착. 같은 역에서 1(도착)·2(출발)가 이어지면 새 도착이 아니다 (save_positions와 같다).
        new_arrival = p['train_status'] == '1' and not (
            state and state['station_id'] == p['station_id'] and state['train_status'] in ('1', '2'))
        if new_arrival:
            gap = (observed - previous_time).total_seconds() if previous_time else None
            arrival = dict(event_id=identity(['arrival', event['event_id']]), date_kst=p['date_kst'],
                           dow=p['dow'], line=p['line'], train_no=p['train_no'], station_id=p['station_id'],
                           station_name=p.get('station_name'), direction=p['direction'],
                           observed_at=observed.isoformat(), quality=arrival_quality(gap),
                           destination=raw.get('statnTnm'), position_event_id=event['event_id'])
            values = self.matcher(p['date_kst']).values({**arrival, 'position_payload': dumps(raw)})
            if self.write_db:
                self.save(arrival, values)
            # 실시간 화면용 지연: stream_state.Processor와 같은 기준
            usable = (values['match_status'] == 'matched_observation_interval'
                      and -120 <= values['delay_seconds'] <= 1200)
            delay = {**values, 'direction': p['direction'], 'destination': raw.get('statnTnm')} if usable else None

        new_state = dict(observed_at=observed.isoformat(), station_id=p['station_id'],
                         train_status=p['train_status'], delay=delay)
        if self.cache is not None:
            self.publish(event, observed, delay)
        return new_state, 'arrival' if new_arrival else 'position'

    # --- 저장 -----------------------------------------------------------------
    def save(self, arrival, values):
        columns = list(values)
        updates = ','.join(f'{c}=excluded.{c}' for c in columns if c != 'arrival_id')
        with self.store.db:
            self.store.insert('arrivals', arrival)
            self.store.db.execute(
                f"INSERT INTO delays ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)}) "
                f"ON CONFLICT(arrival_id) DO UPDATE SET {updates}", tuple(values.values()))

    def publish(self, event, observed, delay):
        """지금 보이는 열차만 Redis에 (90초 넘은 기록은 '지금 여기 있다'고 띄우지 않는다)."""
        current = self.clock()
        if not -5 <= (current - observed).total_seconds() <= FRESH:
            return False
        p = event['position']
        key = PREFIX + identity([p['date_kst'], p['line'], p['direction'], p['train_no']])
        epoch = observed.timestamp()
        value = dict(event_id=event['event_id'], observed_epoch=epoch, position=p,
                     payload=event['payload'], delay=delay, processed_at=current.isoformat())
        return bool(self.cache.eval(SAVE, 2, key, PREFIX + 'index', epoch, dumps(value),
                                    current.timestamp() - LIVE_TTL_SECONDS))


# --- Flink 연결 (아래는 Flink 안에서만 import) ---------------------------------------
def build(args):
    from pyflink.common import Types, WatermarkStrategy
    from pyflink.common.serialization import SimpleStringSchema
    from pyflink.common.time import Time
    from pyflink.datastream import StreamExecutionEnvironment
    from pyflink.datastream.connectors.kafka import (KafkaOffsetResetStrategy, KafkaOffsetsInitializer,
                                                     KafkaSource)
    from pyflink.datastream.functions import KeyedProcessFunction, RuntimeContext
    from pyflink.datastream.state import StateTtlConfig, ValueStateDescriptor

    class TrainProcess(KeyedProcessFunction):
        def open(self, ctx: RuntimeContext):
            from src.subway_collect.config import Config
            from src.subway_collect.storage import Store
            from src.subway_collect.stream_state import MatcherCache, redis_client
            logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
            # Store는 root/data 폴더를 만든다. 저장소는 읽기 전용으로 마운트하므로 쓸 수 있는 곳을 따로 준다.
            self.store = Store(Path(os.environ.get('YEOYU_WORK_DIR') or ROOT), initialize=False)
            config = Config.load(root=ROOT)
            cache = redis_client(args.redis_url) if args.redis_url else None
            self.logic = TrainStream(self.store, MatcherCache(self.store, config), cache, write_db=not args.no_db)
            descriptor = ValueStateDescriptor('train', Types.PICKLED_BYTE_ARRAY())
            descriptor.enable_time_to_live(StateTtlConfig.new_builder(Time.hours(STATE_TTL_HOURS)).build())
            self.state = ctx.get_state(descriptor)
            group = ctx.get_metrics_group()
            self.counters = {name: group.counter(name) for name in
                             ('arrival', 'position', 'duplicate_or_reversed', 'skipped_quality', 'invalid')}

        def process_element(self, value, ctx):
            key, raw = value
            if key == 'invalid':
                self.counters['invalid'].inc()
                LOG.warning('Dropped event that breaks the position contract: %.200s', raw)
                return
            # DB·Redis 오류는 그대로 올려 작업을 실패시킨다 → 마지막 체크포인트부터 다시 (오프셋을 건너뛰지 않는다)
            state, result = self.logic.handle(json.loads(raw), self.state.value())
            if state is not None:
                self.state.update(state)
            self.counters[result].inc()
            if result == 'arrival' and args.print_arrivals:
                yield key

        def close(self):
            self.store.close()

    env = StreamExecutionEnvironment.get_execution_environment()
    env.set_parallelism(1)   # 시간표 색인(약 350MB)이 병렬 수만큼 복사된다. 지금 양이면 1로 충분하다.
    reset = KafkaOffsetResetStrategy.EARLIEST if args.start == 'earliest' else KafkaOffsetResetStrategy.LATEST
    source = (KafkaSource.builder()
              .set_bootstrap_servers(args.bootstrap_servers)
              .set_topics(args.topic)
              .set_group_id(args.group)
              .set_starting_offsets(KafkaOffsetsInitializer.committed_offsets(reset))
              .set_value_only_deserializer(SimpleStringSchema())
              .set_property('commit.offsets.on.checkpoint', 'true')
              .build())
    (env.from_source(source, WatermarkStrategy.no_watermarks(), 'kafka-positions')
        .map(parse, output_type=Types.TUPLE([Types.STRING(), Types.STRING()])).name('parse')
        .key_by(lambda pair: pair[0], key_type=Types.STRING())
        .process(TrainProcess(), output_type=Types.STRING()).name('arrival-delay-live')
        .print().name('arrivals-log'))
    return env


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--bootstrap-servers', default=os.environ.get('KAFKA_BOOTSTRAP_SERVERS', 'localhost:9092'))
    parser.add_argument('--topic', default=TOPIC)
    parser.add_argument('--group', default=GROUP)
    parser.add_argument('--start', choices=('latest', 'earliest'), default='latest',
                        help='커밋된 오프셋이 없을 때 시작점. 서버 첫 실행은 latest (지난 기록은 이미 DB에 있다)')
    parser.add_argument('--redis-url', default=os.environ.get('REDIS_URL', 'redis://localhost:6379/0'),
                        help="빈 문자열이면 Redis에 쓰지 않는다 (지난 기록 재생 검증용)")
    parser.add_argument('--no-db', action='store_true', help='arrivals·delays를 저장하지 않는다')
    parser.add_argument('--print-arrivals', action='store_true', help='도착마다 TaskManager 로그에 한 줄')
    args = parser.parse_args(argv)
    build(args).execute('yeoyu-stream')


if __name__ == '__main__':
    main()
