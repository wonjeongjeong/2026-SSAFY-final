"""Run with spark-submit in the existing batch image; never connects to production."""
from datetime import date
import importlib.util
import os
from pathlib import Path
import unittest

JOB=Path(os.environ.get('YEOYU_DELAY_STATS_JOB',str(Path(__file__).resolve().parents[1]/'pipelines/batch/jobs/delay_stats.py')))
spec=importlib.util.spec_from_file_location('minute_job',JOB)
job=importlib.util.module_from_spec(spec);spec.loader.exec_module(job)


@unittest.skipUnless(importlib.util.find_spec('pyspark'), 'Run in Spark batch image')
class MinuteStatsSparkTests(unittest.TestCase):
    def test_same_weekday_0805_and_0840_are_not_pooled(self):
        from pyspark.sql import SparkSession
        spark=SparkSession.builder.appName('minute-stats-regression').getOrCreate()
        try:
            records=[(date(2026,12,14),'2','station','1','MON',8,5,30.0),
                     (date(2026,12,21),'2','station','1','MON',8,5,90.0),
                     (date(2026,12,14),'2','station','1','MON',8,40,180.0),
                     (date(2026,12,21),'2','station','1','MON',8,40,300.0)]
            frame=spark.createDataFrame(records,['date_kst','line','station_name','direction','dow','hour','minute','delay_seconds'])
            rows=job.compute(frame,date(2026,12,21),minute=True).where("window_days=30 AND dow='MON'").collect()
            self.assertEqual({r.minute:(r.mean_seconds,r.samples) for r in rows},{5:(60.0,2),40:(240.0,2)})
            old=job.compute(frame,date(2026,12,21)).where("window_days=30 AND dow='MON'").collect()
            self.assertEqual(len(old),1)
            self.assertEqual(old[0].mean_seconds,150.0)
        finally:
            spark.stop()


if __name__=='__main__': unittest.main()
