"""Airflow 설정값을 .env에서 만든다. Airflow가 *_CMD 설정으로 실행해 출력을 그대로 값으로 쓴다(줄바꿈 없이 출력).

  python airflow_conn.py          → 기록용 DB 주소 (AIRFLOW__DATABASE__SQL_ALCHEMY_CONN_CMD)
  python airflow_conn.py secret   → 웹서버 비밀 키 (AIRFLOW__WEBSERVER__SECRET_KEY_CMD)

기록용 DB는 같은 PostgreSQL 안의 별도 데이터베이스(airflow)라 서비스 데이터(subway)와 표가 섞이지 않는다.
"""
import os
import sys
from urllib.parse import urlsplit, urlunsplit

if sys.argv[1:] == ['secret']:
    value = os.environ['AIRFLOW_SECRET_KEY']
else:
    u = urlsplit(os.environ['DATABASE_URL'])
    value = urlunsplit(('postgresql+psycopg2', u.netloc, '/' + os.environ.get('AIRFLOW_DB_NAME', 'airflow'), u.query, ''))
sys.stdout.write(value)
