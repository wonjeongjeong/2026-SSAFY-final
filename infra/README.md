# EC2 운영 구성

운영 경로는 `브라우저 → EC2 Nginx(HTTPS) → EC2 subway-web(127.0.0.1:5173)`입니다. Nginx는 프록시이며 화면과 API 계산은 EC2의 `subway-web.service`가 담당합니다. 웹 앱은 `127.0.0.1:8787/snapshot`에서 같은 EC2의 실시간 스냅샷을 읽고, PostgreSQL의 최근 수집 상태를 직접 읽습니다. EC2 웹 프로세스가 SSH로 EC2 자신이나 팀원 노트북에 접속할 필요가 없습니다.

## 배포 반영

EC2의 저장소에서 실행합니다. `DATABASE_URL`과 서울 API 키는 EC2 저장소의 `.env`에만 두세요.

```bash
cd ~/2026-SSAFY-final
git pull --ff-only origin main
npm ci --prefix services/frontend
npm run build --prefix services/frontend
.venv-kafka/bin/pip install -r services/backend/requirements.txt
docker compose -f infra/kafka.compose.yml up -d --wait
.venv-kafka/bin/python scripts/sync_web_timetable.py --local
sudo install -m 0644 infra/subway-stream-api.service /etc/systemd/system/subway-stream-api.service
sudo install -m 0644 infra/subway-kafka-publisher.service /etc/systemd/system/subway-kafka-publisher.service
sudo install -m 0644 infra/subway-web.service /etc/systemd/system/subway-web.service
sudo systemctl daemon-reload
```

최초 한 번은 운영 비밀 설정 파일을 만듭니다. 파일은 Git에 올라가지 않습니다.

```bash
umask 077
printf 'DJANGO_SECRET_KEY=%s\nDJANGO_ALLOWED_HOSTS=yeoyu-subway.duckdns.org,127.0.0.1,localhost\nDJANGO_DEBUG=0\n' "$(openssl rand -hex 32)" > config/django.env
```

여유 AI(말로 묻는 비서)를 켜려면 같은 파일에 OpenAI 호환 API 설정 세 줄을 더합니다(SSAFY GMS 키 등). 없으면 비서 버튼이 보이지 않고 다른 기능은 그대로입니다.

```bash
AI_API_KEY=발급받은키
AI_BASE_URL=https://.../v1        # GMS 안내 페이지의 OpenAI 호환 주소 (/chat/completions 앞까지)
AI_MODEL=gpt-4o-mini              # GMS에서 쓸 수 있는 모델 이름
```

`subway-web.service`는 Django/Gunicorn을 127.0.0.1:5173에서 실행하고 Vue 정적 파일은 WhiteNoise로 제공합니다. Vue 소스가 바뀌면 `npm ci`와 `npm run build`를 먼저 실행한 뒤 서비스를 재시작합니다. Nginx 설정과 공개 주소는 그대로입니다.

Kafka publisher가 아직 설정되지 않았다면 EC2 안에서 브로커와 최초 위치 커서를 초기화합니다.

```bash
printf 'KAFKA_BOOTSTRAP_SERVERS=localhost:9092\n' > config/kafka-publisher.env
.venv-kafka/bin/python kafka_pipeline.py init --bootstrap-servers localhost:9092
.venv-kafka/bin/python kafka_pipeline.py publish --bootstrap-servers localhost:9092 --start latest --once
sudo docker compose -f infra/flink.compose.yml up -d
sudo systemctl enable --now subway-collector subway-kafka-publisher subway-stream-api subway-web
```

실시간 처리(Kafka → Redis·도착·지연)는 Flink 컨테이너(`infra/flink.compose.yml`)가 맡습니다. 옛 Python 소비자 `subway-stream-consumer`는 2026-12-19부터 꺼 두었고, Flink를 되돌릴 때만 씁니다: `sudo docker compose -f infra/flink.compose.yml down && sudo install -m 0644 infra/subway-stream-consumer.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now subway-stream-consumer`.

시간표 내보내기는 EC2 PostgreSQL을 읽어 비밀정보가 없는 압축 캐시를 생성합니다. 웹 서비스도 시작할 때 같은 동기화를 시도합니다. 수집 데이터는 PostgreSQL에 유지됩니다. Kafka·Redis Docker 컨테이너도 EC2에서 실행해야 EC2 수집기에서 실시간 스트림 경로가 이어집니다. 팀원 노트북의 `localhost` 서비스는 EC2에서 접근할 수 없습니다.

Kafka publisher가 PostgreSQL의 새 위치를 EC2 내부 Kafka에 전달하고, Flink가 Redis 상태를 갱신합니다. 그 뒤 stream API가 8787에서 실시간 지연 스냅샷을 제공합니다. Docker stack은 EC2에서 실행해야 합니다. 팀원 노트북에서 실행하면 EC2의 `localhost:9092`나 `localhost:6379`와는 별개입니다. [스트리밍 배포 절차](../pipelines/streaming/README.md)를 참고하세요.

Nginx는 그대로 둡니다. 외부에 공개하는 포트는 80/443만 유지하고 5173, 8787, 5432, 6379, 9092는 loopback/내부에서만 접근하게 하세요. 배포 후 아래 응답을 각각 확인합니다.

```bash
curl -fsS http://127.0.0.1:8787/snapshot
curl -fsS http://127.0.0.1:5173/api/health
curl -fsS http://127.0.0.1:5173/api/collector
sudo systemctl status subway-collector subway-kafka-publisher subway-stream-api subway-web nginx --no-pager
```

`/api/health`는 웹 프로세스 상태, `/api/collector`는 PostgreSQL 수집 이력, `/snapshot`은 현재 Redis 실시간 위치·지연 스냅샷을 확인합니다. 수집 시간 밖에는 `/snapshot`이 `available:false`일 수 있으며 이는 SSH 연결 오류와 다릅니다.

`kafka.compose.yml`은 Kafka·Redis를 loopback에만 공개합니다. Flink, HDFS, Spark, Airflow, Grafana는 이 운영 경로에 필요하지 않습니다.
