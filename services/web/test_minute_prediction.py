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
