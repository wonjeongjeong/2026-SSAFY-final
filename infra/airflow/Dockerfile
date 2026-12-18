# Airflow 2.10 + Spark(로컬 모드). Spark는 Airflow 작업이 돌 때만 뜨고 끝나면 사라진다.
# Spark 컨테이너를 따로 두지 않는 이유: Airflow에 도커 제어 권한(docker.sock)을 주지 않아도 되고, 상시 메모리가 들지 않는다.
FROM apache/airflow:2.10.5-python3.11

USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends openjdk-17-jre-headless procps \
 && rm -rf /var/lib/apt/lists/* \
 && ln -s "$(dirname "$(dirname "$(readlink -f "$(command -v java)")")")" /opt/java \
 && mkdir -p /opt/spark-jars \
 && curl -fsSL -o /opt/spark-jars/postgresql.jar \
      https://repo1.maven.org/maven2/org/postgresql/postgresql/42.7.4/postgresql-42.7.4.jar
COPY airflow_conn.py /opt/yeoyu-airflow/airflow_conn.py
ENV JAVA_HOME=/opt/java \
    AIRFLOW__DATABASE__SQL_ALCHEMY_CONN_CMD="python /opt/yeoyu-airflow/airflow_conn.py" \
    AIRFLOW__WEBSERVER__SECRET_KEY_CMD="python /opt/yeoyu-airflow/airflow_conn.py secret"

USER airflow
RUN pip install --no-cache-dir "apache-airflow==2.10.5" "pyspark==3.5.3"
