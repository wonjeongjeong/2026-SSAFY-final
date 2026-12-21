"""일 배치 Spark 작업의 순수 함수 테스트 (Spark 없이 돈다).

Spark 결과 자체는 이미지 안에서 PostgreSQL percentile_cont와 대조해 확인한다 (pipelines/batch/README.md).
"""
from datetime import date
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pipelines' / 'batch' / 'jobs'))
import delay_stats  # noqa: E402


class DelayStatsJobTests(unittest.TestCase):
    def test_jdbc_options_from_database_url(self):
        options = delay_stats.jdbc_options('postgresql://subway:p%40ss@127.0.0.1:5432/subway')
        self.assertEqual(options['url'], 'jdbc:postgresql://127.0.0.1:5432/subway')
        self.assertEqual((options['user'], options['password']), ('subway', 'p@ss'))
        self.assertIn('max_parallel_workers_per_gather = 0', options['sessionInitStatement'])

    def test_source_query_reads_30_days_ending_on_stat_date(self):
        query = delay_stats.source_query(date(2026, 12, 17))
        self.assertIn("BETWEEN DATE '2026-11-18' AND DATE '2026-12-17'", query)
        self.assertIn("match_status = 'matched_observation_interval'", query)
        self.assertIn('BETWEEN -120 AND 1200', query)

    def test_stream_api_history_reads_this_job_output(self):
        # 스트림 API는 30일 지연을 직접 묶지 않고 이 작업의 결과(delay_stats, 30일)를 읽는다.
        # 방향 키는 이 작업의 DIRECTION 규칙 하나뿐이라 추천 코드가 같은 키로 찾는다.
        source = (Path(__file__).resolve().parents[1] / 'src' / 'subway_collect' / 'stream_state.py').read_text(encoding='utf-8')
        self.assertIn('FROM delay_stats WHERE window_days=30', source)
        # delays는 최근 30분 열차 확인(known_positions)에만 읽는다. 30일치를 직접 묶는 계산은 없어야 한다.
        for heavy in ("interval '30 days'", 'timedelta(days=30)'):
            self.assertNotIn(heavy, source)
        self.assertIn('PROGRESS_RETENTION_SECONDS = 1800', source)

    def test_source_query_preserves_scheduled_minute(self):
        query = delay_stats.source_query(date(2026, 12, 17))
        self.assertIn("to_char(d.scheduled_at AT TIME ZONE 'Asia/Seoul', 'MI')", query)
        self.assertIn('AS minute', query)


if __name__ == '__main__':
    unittest.main()
