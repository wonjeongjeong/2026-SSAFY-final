# Django API

추천 알고리즘과 시간표·실시간 데이터 모듈은 기존 Python 구현을 재사용합니다. Django는 기존 API 경로를 유지하고, Vue 빌드 결과를 같은 호스트에서 제공합니다.

## 로컬 실행

저장소 루트에서 두 터미널을 사용합니다.

```powershell
python -m pip install -r services/backend/requirements.txt
python services/backend/manage.py runserver 127.0.0.1:8000
```

```powershell
cd services/frontend
npm ci
npm run dev
```

Vue 개발 서버는 `http://127.0.0.1:5173`, Django API는 `http://127.0.0.1:8000`입니다. Vite가 `/api` 요청을 Django로 프록시합니다.

## 운영 실행

```bash
npm ci --prefix services/frontend
npm run build --prefix services/frontend
.venv-kafka/bin/pip install -r services/backend/requirements.txt
.venv-kafka/bin/python services/backend/manage.py collectstatic --noinput
.venv-kafka/bin/gunicorn --chdir services/backend --bind 127.0.0.1:5173 --workers 2 --timeout 60 yeoyu.wsgi:application
```

운영에서는 `DJANGO_SECRET_KEY`와 `DJANGO_ALLOWED_HOSTS`를 환경에 지정합니다. Vue 진입점은 `services/frontend/src/App.vue`이며, 화면 상태와 이벤트는 Vue 컴포넌트가 관리합니다. 시간표 계산·경로 탐색은 Django API가 기존 Python 알고리즘을 호출합니다.

## 기존 API

- `GET /api/health`
- `GET /api/network`
- `GET /api/collector`
- `POST /api/recommendations`
- `POST /api/trip/update`
