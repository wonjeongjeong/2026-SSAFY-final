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

    def test_direction_rule_matches_stream_api_history(self):
        # 추천 코드가 스트림 API 30일 평균 대신 delay_stats를 읽어도 같은 방향 키로 찾도록 같은 규칙을 쓴다.
        source = (Path(__file__).resolve().parents[1] / 'src' / 'subway_collect' / 'stream_state.py').read_text()
        self.assertIn(delay_stats.DIRECTION.replace(' ', ''), source.replace(' ', ''))


if __name__ == '__main__':
    unittest.main()
