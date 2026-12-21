import io
import json
import unittest
from unittest.mock import patch

import live_data


class SnapshotWeekdayCacheTests(unittest.TestCase):
    @patch.dict('os.environ',{'LIVE_SNAPSHOT_URL':'http://127.0.0.1:8787/snapshot'})
    @patch('live_data.urlopen')
    def test_future_weekday_cannot_reuse_today_history(self,fetch):
        live_data._cached=None;live_data._expires=0;live_data._cached_days=None
        fetch.side_effect=[io.BytesIO(json.dumps({'available':False,'historical_stat_date':day}).encode()) for day in ('MON','TUE')]
        self.assertEqual(live_data.live_snapshot(('MON',))['historical_stat_date'],'MON')
        self.assertEqual(live_data.live_snapshot(('MON',))['historical_stat_date'],'MON')
        self.assertEqual(live_data.live_snapshot(('TUE',))['historical_stat_date'],'TUE')
        self.assertEqual(fetch.call_count,2)
        self.assertIn('history_days=TUE',fetch.call_args.args[0])
