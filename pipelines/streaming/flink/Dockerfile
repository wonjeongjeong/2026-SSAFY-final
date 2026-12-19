# Flink 1.20 (Java 17) + PyFlink + 기존 Python 처리 코드가 쓰는 라이브러리.
# PyFlink 리눅스 휠은 x86_64만 있다: 서버(m7i)는 그대로, Apple Silicon Mac에서는 linux/amd64 에뮬레이션으로 돈다.
FROM flink:1.20.6-scala_2.12-java17

USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-pip python-is-python3 \
    && rm -rf /var/lib/apt/lists/*

RUN pip3 install --no-cache-dir apache-flink==1.20.6 "psycopg[binary]>=3.2,<3.3" redis==5.2.1

# Kafka 연결(jar)과 Python 작업 실행기(application 모드에서 PythonDriver)
RUN wget -q -O /opt/flink/lib/flink-sql-connector-kafka-3.4.0-1.20.jar \
      https://repo1.maven.org/maven2/org/apache/flink/flink-sql-connector-kafka/3.4.0-1.20/flink-sql-connector-kafka-3.4.0-1.20.jar \
    && cp /opt/flink/opt/flink-python-1.20.6.jar /opt/flink/lib/ \
    && mkdir -p /opt/flink/checkpoints && chown -R flink:flink /opt/flink/lib /opt/flink/checkpoints

