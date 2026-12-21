from datetime import date
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from subway_collect.stream_state import minute_history, HISTORY_COLUMNS


class MinuteHistoryTests(unittest.TestCase):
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
