from datetime import datetime
import unittest

from prediction import apply_live
from live_data import history_days_between, snapshot_endpoint
from timetable_data import KST, station_id


def stamp(minute):
    return datetime(2026, 12, 21, 8, minute, tzinfo=KST).timestamp()


def train(number, minute):
    return {'id': number, 'number': number, 'line': '2', 'direction': '1',
            'stops': [{'station': station_id('2', '역삼'), 'arrival': stamp(minute), 'departure': stamp(minute)},
                      {'station': station_id('2', '강남'), 'arrival': stamp(minute+10), 'departure': stamp(minute+10)}]}


class MinutePredictionTests(unittest.TestCase):
    def test_same_hour_has_independent_minute_averages(self):
        common={'line':'2','station_name':'역삼','direction':'1','dow':'MON','hour':'08','samples':4}
        feed={'available':False,'historical_delays':[
            {**common,'minute':'05','delay_seconds':30},
            {**common,'minute':'40','delay_seconds':300}]}
        values,_=apply_live([train('a',5),train('b',40),train('c',15)],feed,datetime.fromtimestamp(stamp(0),KST))
        self.assertEqual([r['stops'][0]['delay_seconds'] for r in values],[30,300,0])
        self.assertTrue(all(r['stops'][1]['delay_seconds']==0 for r in values))

    def test_compact_snapshot_and_old_hourly_data(self):
        feed={'available':False,'historical_delay_columns':[
            'line','station_name','direction','dow','hour','minute','delay_seconds','samples'],
            'historical_delay_rows':[['2호선','역삼','1','MON','08','05',45,4]],
            'historical_delays':[{'line':'2','station_name':'역삼','direction':'1','dow':'MON','hour':'08','delay_seconds':999,'samples':99}]}
        values,_=apply_live([train('a',5),train('b',40)],feed,datetime.fromtimestamp(stamp(0),KST))
        self.assertEqual([r['stops'][0]['delay_seconds'] for r in values],[45,0])

    def test_time_order_is_preserved_when_next_minute_has_no_samples(self):
        raw=train('a',40)
        raw['stops'][1]['arrival']=raw['stops'][1]['departure']=stamp(42)
        feed={'available':False,'historical_delays':[{'line':'2','station_name':'역삼','direction':'1',
              'dow':'MON','hour':'08','minute':'40','samples':4,'delay_seconds':300}]}
        values,_=apply_live([raw],feed,datetime.fromtimestamp(stamp(0),KST))
        first,second=values[0]['stops']
        self.assertGreater(second['arrival'],first['departure'])
        self.assertEqual(second['basis'],'historical_projection')

    def test_future_search_requests_its_weekdays(self):
        start=datetime(2026,12,21,23,0,tzinfo=KST)
        end=datetime(2026,12,22,2,0,tzinfo=KST)
        self.assertEqual(history_days_between(start,end),('MON','TUE'))
        url=snapshot_endpoint('http://localhost:8787/snapshot?test=1',('MON','TUE'))
        self.assertIn('history_days=MON%2CTUE',url)
        self.assertIn('test=1',url)


class KeepOrderTests(unittest.TestCase):
    def history(self,minute,delay):
        return {'line':'2','station_name':'역삼','direction':'1','dow':'MON','hour':'08','minute':f'{minute:02d}',
                'samples':4,'delay_seconds':delay}

    def test_unverified_train_does_not_overtake_the_train_ahead(self):
        # 앞 열차(05분)는 평소 지연 10분 → 15:00, 뒤 열차(08분)는 지연 기록 없음 → 08:00이면 앞지름
        feed={'available':False,'historical_delays':[self.history(5,600)]}
        values,stats=apply_live([train('a',5),train('b',8)],feed,datetime.fromtimestamp(stamp(0),KST))
        first,second=(r['stops'][0] for r in values)
        self.assertEqual(second['arrival'],first['arrival'])   # 앞 열차보다 먼저 오지 않게 (FOLLOW_SECONDS=0)
        self.assertEqual(second['basis'],'follow_previous')
        self.assertEqual(stats['follow_shifted'],1)

    def test_follow_gap_is_capped_by_scheduled_gap(self):
        from unittest import mock
        feed={'available':False,'historical_delays':[self.history(5,600)]}
        with mock.patch('prediction.FOLLOW_SECONDS',120):
            values,_=apply_live([train('a',5),train('b',6)],feed,datetime.fromtimestamp(stamp(0),KST))
        first,second=(r['stops'][0] for r in values)
        self.assertEqual(second['arrival']-first['arrival'],60)

    def test_express_and_local_are_separate(self):
        express=train('b',8);express['express']=True
        feed={'available':False,'historical_delays':[self.history(5,600)]}
        values,_=apply_live([train('a',5),express],feed,datetime.fromtimestamp(stamp(0),KST))
        self.assertEqual(values[1]['stops'][0]['arrival'],stamp(8))

    def test_train_ahead_is_not_later_than_live_train_behind(self):
        # 사당 사례: 앞 열차(05분)는 평소 지연 10분 → 15:00, 뒤 열차(08분)는 실시간 +2분 → 10:00
        now=datetime.fromtimestamp(stamp(10),KST)
        feed={'available':True,'historical_delays':[self.history(5,600)],
              'delays':[{'match_status':'matched_observation_interval','delay_seconds':120,'line':'2호선',
                         'station_name':'역삼','observed_at':datetime.fromtimestamp(stamp(10),KST).isoformat(),
                         'direction':'1','train_no':'b','destination':'','scheduled_at':datetime.fromtimestamp(stamp(8),KST).isoformat()}]}
        values,_=apply_live([train('a',5),train('b',8)],feed,now)
        first,second=(r['stops'][0] for r in values)
        self.assertTrue(second['basis'].startswith('live_'))
        self.assertEqual(second['arrival'],stamp(10))
        self.assertEqual(first['arrival'],stamp(10))   # 뒤 실시간 열차(10:00)보다 늦지 않게
        self.assertGreaterEqual(first['arrival'],first['scheduled_arrival'])

    def test_nothing_changes_when_order_is_already_fine(self):
        feed={'available':False,'historical_delays':[self.history(5,30)]}
        values,stats=apply_live([train('a',5),train('b',8)],feed,datetime.fromtimestamp(stamp(0),KST))
        self.assertEqual(stats['follow_shifted'],0)
        self.assertEqual([r['stops'][0]['delay_seconds'] for r in values],[30,0])
