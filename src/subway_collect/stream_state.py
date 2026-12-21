"""Source-time ordered serving state; Redis writes precede Kafka commits."""
import argparse
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import threading
import time
from urllib.parse import parse_qs, urlsplit

from .config import Config, now, source_time
from .derive import DelayMatcher, arrival_quality
from .storage import Store, dumps, identity

PREFIX = 'subway:live:v1:'
FRESH = 90  # 실시간 지도 전용: 90초 넘게 새 기록이 없는 열차는 "지금 여기 있다"고 띄우지 않는다.
SAVE = """
local old = redis.call('GET', KEYS[1])
if old and tonumber(cjson.decode(old).observed_epoch) >= tonumber(ARGV[1]) then return 0 end
redis.call('SET', KEYS[1], ARGV[2], 'EX', 180)
redis.call('ZADD', KEYS[2], ARGV[1], KEYS[1])
redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', ARGV[3])
return 1
"""


def redis_client(url):
    from redis import Redis
    return Redis.from_url(url, decode_responses=True, socket_timeout=3, socket_connect_timeout=3)


class Processor:
    def __init__(self, cache, matcher_factory, clock=now):
        self.cache, self.matcher_factory, self.clock = cache, matcher_factory, clock
        self.matcher, self.date, self.refresh_at = None, None, 0

    def process(self, event):
        if event.get('schema_version') != 1 or event.get('measurement_kind') != 'train_position':
            raise ValueError('Unsupported event contract')
        p, raw = event['position'], event['payload']
        for field in ('date_kst', 'line', 'direction', 'train_no', 'station_id', 'train_status'):
            if not isinstance(p.get(field), str):
                raise ValueError('Invalid position identity')
        if p['event_id'] != event['event_id'] or raw.get('trainNo') is None:
            raise ValueError('Invalid event identity')
        observed, current = source_time(event.get('source_timestamp')), self.clock()
        if observed is None or not -5 <= (current-observed).total_seconds() <= FRESH:
            return 'stale'
        if p.get('quality') not in ('ok', 'fresh') or p.get('observed_at') != event['source_timestamp']:
            return 'stale'
        key = PREFIX + identity([p['date_kst'], p['line'], p['direction'], p['train_no']])
        previous = self.cache.get(key)
        previous = json.loads(previous) if previous else None
        epoch = observed.timestamp()
        if previous and previous['observed_epoch'] >= epoch:
            return 'duplicate_or_reversed'
        delay = previous.get('delay') if previous else None
        if delay and (observed-source_time(delay['observed_at'])).total_seconds() > FRESH:
            delay = None
        old = previous['position'] if previous else None
        new_arrival = p['train_status'] == '1' and not (
            old and old['station_id'] == p['station_id'] and old['train_status'] in ('1', '2'))
        if new_arrival:
            gap = epoch-previous['observed_epoch'] if previous else None
            quality = arrival_quality(gap)
            arrival = dict(event_id=identity(['arrival', event['event_id']]), date_kst=p['date_kst'],
                dow=p['dow'], line=p['line'], train_no=p['train_no'], direction=p['direction'],
                station_name=p.get('station_name'), observed_at=observed.isoformat(),
                quality=quality, destination=raw.get('statnTnm'), position_payload=dumps(raw))
            tick = time.monotonic()
            if self.matcher is None or self.date != p['date_kst'] or tick >= self.refresh_at:
                self.matcher = self.matcher_factory(p['date_kst'])
                self.date, self.refresh_at = p['date_kst'], tick+30
            calculated = self.matcher.values(arrival)
            # Very early matches can be another circulation of the same train.
            # Keep historical matcher outputs separate from serving confidence.
            usable = (calculated['match_status'] == 'matched_observation_interval'
                      and -120 <= calculated['delay_seconds'] <= 1200)
            delay = {**calculated, 'direction':p['direction'], 'destination':raw.get('statnTnm')} if usable else None
        value = dict(event_id=event['event_id'], observed_epoch=epoch, position=p,
                     payload=raw, delay=delay, processed_at=current.isoformat())
        saved = self.cache.eval(SAVE, 2, key, PREFIX+'index', epoch, dumps(value), current.timestamp()-180)
        return 'stored' if saved else 'duplicate_or_reversed'


def snapshot(cache, current=None, store=None):
    current = current or now()
    keys = cache.zrangebyscore(PREFIX+'index', current.timestamp()-FRESH, current.timestamp()+5)
    entries = [json.loads(v) for v in cache.mget(keys) if v] if keys else []
    entries = [e for e in entries if -5 <= current.timestamp()-e['observed_epoch'] <= FRESH]
    delays = [e['delay'] for e in entries if e.get('delay') and
              -5 <= (current-source_time(e['delay']['observed_at'])).total_seconds() <= FRESH]
    history=[]
    if store is not None:
        try:
            # 과거 지연 패턴은 Spark 일 배치(delay_stats, 평일 21:00)가 계산해 둔 최근 30일 값을 읽는다.
            # 전에는 여기서 30일치 delays를 직접 묶었는데, PostgreSQL 병렬 쿼리가 컨테이너 공유 메모리(64MB)를
            # 넘겨 DiskFull 오류가 났다. 같은 조건(방향·-120~1200초·표본 2개 이상)으로 계산된 값이라 결과 형식은 같다.
            cursor=store.db.execute(
                "SELECT line,station_name,direction,dow,lpad(hour::text,2,'0') AS hour,"
                "mean_seconds AS delay_seconds,samples,p50_seconds,p90_seconds "
                "FROM delay_stats WHERE window_days=30 AND dow<>'WEEKDAY' "
                "AND stat_date=(SELECT max(stat_date) FROM delay_stats WHERE window_days=30)")
            columns=[column[0] for column in cursor.description]
            history=[dict(zip(columns,row)) for row in cursor]
        except Exception:
            logging.exception('Historical delay aggregation failed')
    return dict(available=bool(entries), source='kafka_redis', fetched_at=current.isoformat(),
        collected_at=max((e['position']['collected_at'] for e in entries), default=None),
        arrivals=[], positions=[{**e['payload'], 'line':e['position']['line']} for e in entries],
        delays=delays, historical_delays=history, received_rows=len(entries), source_total=len(entries),
        error=None if entries else 'no_fresh_stream_positions')


HISTORY_REFRESH_SECONDS = 300
PROGRESS_REFRESH_SECONDS = 15
PROGRESS_RETENTION_SECONDS = 1800
HISTORY_COLUMNS = ('line', 'station_name', 'direction', 'dow', 'hour', 'minute',
                   'delay_seconds', 'samples', 'p50_seconds', 'p90_seconds')


def minute_history(store):
    """Read a completed minute batch without touching raw observations."""
    cursor = store.db.execute(
        "SELECT line,station_name,direction,dow,lpad(hour::text,2,'0') AS hour,"
        "lpad(minute::text,2,'0') AS minute,mean_seconds AS delay_seconds,samples,p50_seconds,p90_seconds,stat_date "
        "FROM delay_stats_minute WHERE window_days=30 AND dow<>'WEEKDAY' "
        "AND stat_date=(SELECT max(stat_date) FROM delay_stats_minute WHERE window_days=30)")
    by_day = {}
    stat_date = None
    for row in cursor:
        by_day.setdefault(row[3], []).append(list(row[:10]))
        stat_date = str(row[10])
    return {'by_day': by_day, 'stat_date': stat_date, 'ready': stat_date is not None}


def known_positions(store, current):
    """Retain physical progress through feed gaps; never use this as a live ETA."""
    cursor = store.db.execute(
        "SELECT DISTINCT ON (line,train_no,direction) line,train_no,direction,observed_at,payload_json "
        "FROM positions WHERE date_kst IN (?,?) AND observed_at>=? AND observed_at<=? "
        "AND quality IN ('ok','fresh') "
        "ORDER BY line,train_no,direction,observed_at DESC,id DESC",
        (current.date(), (current-timedelta(days=1)).date(),
         current-timedelta(seconds=PROGRESS_RETENTION_SECONDS), current+timedelta(seconds=5)))
    positions=[{**(json.loads(payload) if isinstance(payload,str) else payload),
             'line':line, 'trainNo':number, 'updnLine':direction,
             'recptnDt':observed.isoformat() if hasattr(observed,'isoformat') else observed}
            for line,number,direction,observed,payload in cursor]
    # Reuse the collector's verified identity; never infer a number replacement
    # from the raw position alone. The scheduled station/time identifies the run.
    verified=store.db.execute(
        "SELECT DISTINCT ON (d.line,d.train_no,a.direction) d.line,d.train_no,a.direction,"
        "COALESCE(t.train_no,s.train_no),d.station_name,d.scheduled_at,d.observed_at "
        "FROM delays d JOIN arrivals a ON a.event_id=d.arrival_id "
        "LEFT JOIN timetable t ON t.event_id=d.timetable_event_id "
        "LEFT JOIN static_timetable s ON s.event_id=d.timetable_event_id "
        "WHERE d.date_kst IN (?,?) AND d.observed_at>=? AND d.observed_at<=? "
        "AND d.match_status='matched_observation_interval' AND d.delay_seconds BETWEEN -120 AND 1200 "
        "ORDER BY d.line,d.train_no,a.direction,d.observed_at DESC,d.arrival_id",
        (current.date(),(current-timedelta(days=1)).date(),
         current-timedelta(seconds=PROGRESS_RETENTION_SECONDS),current+timedelta(seconds=5)))
    identities={(line,number,direction):dict(number=matched,station=station,
                scheduled_at=str(scheduled),observed_at=str(observed))
                for line,number,direction,matched,station,scheduled,observed in verified if matched}
    for row in positions:
        identity=identities.get((row['line'],row['trainNo'],row['updnLine']))
        if identity: row['_verified_run']=identity
    return positions


def serve(cache, port, store):
    # 과거 지연(delay_stats)은 뒤에서 5분마다 다시 읽고, 요청에는 직전 결과를 바로 준다.
    # 배치가 새 날짜를 쓰면 다음 갱신 때 따라간다.
    history_cache={'by_day':{}, 'stat_date':None, 'ready':False}
    progress_cache=[]

    def refresh_progress():
        nonlocal progress_cache
        # Separate connection: history refresh must not block progress updates.
        progress_store=Store(store.root,initialize=False)
        while True:
            try:
                progress_cache=known_positions(progress_store,now())
            except Exception:
                logging.exception('Train progress refresh failed; keeping previous observations')
            time.sleep(PROGRESS_REFRESH_SECONDS)
    threading.Thread(target=refresh_progress, name='progress-refresh', daemon=True).start()

    def refresh_history():
        nonlocal history_cache
        while True:
            try:
                history_cache=minute_history(store)
            except Exception:
                logging.exception('Historical delay refresh failed; keeping previous values')
            time.sleep(HISTORY_REFRESH_SECONDS)
    threading.Thread(target=refresh_history, name='history-refresh', daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url=urlsplit(self.path)
            if url.path != '/snapshot':
                self.send_error(404)
                return
            try:
                current=now()
                value=snapshot(cache,current)
                value['known_positions']=progress_cache
                query=parse_qs(url.query)
                days=query.get('history_days',[current.strftime('%a').upper()])[0].split(',')
                if not days or any(day not in ('MON','TUE','WED','THU','FRI','SAT','SUN') for day in days):
                    self.send_error(400)
                    return
                # Compact columns + rows avoid repeating field names for every minute.
                cached=history_cache
                value['historical_delay_columns']=list(HISTORY_COLUMNS)
                value['historical_delay_rows']=[row for day in sorted(set(days)) for row in cached['by_day'].get(day,[])]
                value['historical_resolution']='scheduled_minute'
                value['historical_stat_date']=cached['stat_date']
                value['historical_ready']=cached['ready']
                status=200
            except Exception:
                logging.exception('Stream snapshot request failed')
                value, status = dict(available=False, positions=[], arrivals=[], delays=[], error='stream_state_unavailable'), 503
            body = dumps(value).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass  # 요청한 쪽이 먼저 끊었다. 서버 오류가 아니다.
        def log_message(self, *args):
            pass
    ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()


def consume(consumer, processor):
    while True:
        messages = consumer.consume(num_messages=250, timeout=1)
        if not messages:
            continue
        offsets = {}
        for message in messages:
            if message.error():
                raise RuntimeError('Kafka consume failed')
            # Poison events fail closed without committing this batch.
            processor.process(json.loads(message.value()))
            offsets[(message.topic(),message.partition())] = message.offset()+1
        from confluent_kafka import TopicPartition
        consumer.commit(offsets=[TopicPartition(topic,partition,offset)
            for (topic,partition),offset in offsets.items()], asynchronous=False)


class MatcherCache:
    """Refresh only when source timetables change, not on every 30s tick."""
    def __init__(self, store, config):
        self.store, self.config = store, config
        self.signature, self.matcher = None, None

    def __call__(self, date):
        api = tuple(self.store.db.execute('SELECT count(*),max(event_id) FROM timetable WHERE fetched_date=?',(date,)).fetchone())
        static = tuple(self.store.db.execute('SELECT count(*),max(event_id),max(loaded_at) FROM static_timetable').fetchone())
        from .derive import static_day_type
        signature = (date,api,static,static_day_type(self.store,date,self.config))
        if signature != self.signature:
            self.matcher = DelayMatcher(self.store,date,self.config)
            self.signature = signature
        return self.matcher


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=('consume', 'serve', 'status'))
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--redis-url', default='redis://localhost:6379/0')
    parser.add_argument('--bootstrap-servers', default='localhost:9092')
    parser.add_argument('--group', default='subway-state-v1')
    parser.add_argument('--port', type=int, default=8787)
    args = parser.parse_args()
    cache = redis_client(args.redis_url)
    if args.command == 'serve':
        store=Store(args.root,initialize=False,check_same_thread=False)
        try:
            return serve(cache,args.port,store)
        finally:
            store.close()
    if args.command == 'status':
        print(dumps(snapshot(cache)))
        return
    from confluent_kafka import Consumer
    store = Store(args.root, initialize=False)
    config = Config.load(root=args.root)
    consumer = Consumer({'bootstrap.servers':args.bootstrap_servers, 'group.id':args.group,
        'enable.auto.commit':False, 'enable.auto.offset.store':False,
        'auto.offset.reset':'earliest', 'allow.auto.create.topics':False,
        'session.timeout.ms':120000, 'heartbeat.interval.ms':3000})
    try:
        consumer.subscribe(['subway.positions.raw.v1'])
        consume(consumer, Processor(cache, MatcherCache(store,config)))
    finally:
        consumer.close()
        store.close()


def run():
    try:
        main()
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as error:
        logging.error('Stream worker stopped (%s); offset not advanced for failed event', type(error).__name__)
        return 1
