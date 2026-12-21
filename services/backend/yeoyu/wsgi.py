import logging
import os
import time
from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'yeoyu.settings')
application = get_wsgi_application()

# 웹이 켜질 때(gunicorn 일꾼마다 한 번) 오늘 시간표를 미리 읽는다: 재시작 직후 첫 추천·첫 역 시간표도 바로 나오게.
# 실패해도 웹은 그대로 뜨고, 그때는 예전처럼 첫 요청 때 읽는다.
try:
    started = time.monotonic()
    from api import views  # noqa: F401  (services/web 경로를 sys.path에 넣는다)
    from station_timetable import warm
    warm()
    logging.getLogger('yeoyu').warning('timetable warm-up %.1fs', time.monotonic() - started)
except Exception:
    logging.getLogger('yeoyu').exception('timetable warm-up failed')
