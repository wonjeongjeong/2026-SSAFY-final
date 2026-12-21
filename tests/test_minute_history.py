from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from subway_collect.stream_state import minute_history, known_positions, HISTORY_COLUMNS


class MinuteHistoryTests(unittest.TestCase):
    def test_progress_query_keeps_latest_train_identity_without_creating_eta(self):
        current=datetime(2026,12,21,18,0,tzinfo=timezone.utc)
        store=SimpleNamespace(db=Mock())
        store.db.execute.side_effect=[iter([
            ('2호선','3345','1',current.isoformat(),'{"trainNo":"wrong","recptnDt":"old","trainSttus":"2"}')]),
            iter([('2호선','3345','1','2345','역삼',current.isoformat(),current.isoformat())])]
        rows=known_positions(store,current)
        self.assertEqual(rows[0]['trainNo'],'3345')
        self.assertEqual(rows[0]['_verified_run']['number'],'2345')
        self.assertEqual(rows[0]['recptnDt'],current.isoformat())
        self.assertEqual(rows[0]['trainSttus'],'2')
        query,params=store.db.execute.call_args_list[0].args
        self.assertIn('DISTINCT ON (line,train_no,direction)',query)
        self.assertEqual((params[3]-params[2]).total_seconds(),1805)
        self.assertNotIn('delay_seconds',rows[0])

    def test_history_is_grouped_by_weekday_without_losing_minutes(self):
        store=SimpleNamespace(db=Mock())
        store.db.execute.return_value=iter([
            ('2호선','역삼','1','MON','08','05',60.0,4,55.0,90.0,date(2026,12,20)),
            ('2호선','역삼','1','MON','08','40',240.0,4,230.0,300.0,date(2026,12,20)),
            ('2호선','역삼','1','TUE','08','05',30.0,4,25.0,40.0,date(2026,12,20))])
        value=minute_history(store)
        self.assertTrue(value['ready'])
        self.assertEqual(value['stat_date'],'2026-12-20')
        rows=[dict(zip(HISTORY_COLUMNS,row)) for row in value['by_day']['MON']]
        self.assertEqual([(r['minute'],r['delay_seconds']) for r in rows],[('05',60.0),('40',240.0)])
        self.assertEqual(len(value['by_day']['TUE']),1)
        self.assertIn('FROM delay_stats_minute',store.db.execute.call_args.args[0])

    def test_empty_table_does_not_claim_ready(self):
        store=SimpleNamespace(db=Mock())
        store.db.execute.return_value=iter([])
        self.assertFalse(minute_history(store)['ready'])
